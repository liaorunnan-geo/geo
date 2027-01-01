# -*- coding: utf-8 -*-
"""国内 AI 引擎自动采样 worker（v0.8，参考 paocong 的 agent-browser 封装）。

用法（在 geo 目录、本机有 Chrome + agent-browser 时）：
  python -m app.agent.ai_sampler --list-engines
  python -m app.agent.ai_sampler --product-id 1 --engines doubao,deepseek,kimi \
      --repeats 3 --phase baseline --headed
  python -m app.agent.ai_sampler --product-id 1 --dry-run        # 只打印矩阵，不启动浏览器/不写数据

说明：
- 复用 paocong 的 agent-browser CLI 封装思路：独立 --session、持久 --profile、--json 输出、eval -b 执行 JS、screenshot、错误/超时清理。
- 每个引擎使用持久 profile（默认 data/sampler-profile），首次运行请带 --headed 人工登录/过验证码；worker 不绕过平台风控。
- 采到结果后调 POST /api/ai-analysis/runs（source=sampler, sample_index, test_batch, phase），复用现有分析/存库逻辑。
- 引擎页面 DOM 可能变化：选择器集中在 ENGINES 配置；失败会记录 login_required / input_not_found / selector_changed / timeout，不会编造答案。
- 第一次使用请先用 --headed --repeats 1 --limit-questions 1 验证 1 个引擎能否正常登录、发问、取到回答和引用。
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import httpx

ROOT = Path(__file__).resolve().parents[2]


@dataclass
class EngineConfig:
    key: str
    name: str
    url: str
    new_chat_texts: list = field(default_factory=list)
    input_selectors: list = field(default_factory=list)
    send_texts: list = field(default_factory=list)
    answer_selectors: list = field(default_factory=list)


ENGINES = {
    # 豆包优先（视频：字节生态/豆包主战场）
    "doubao": EngineConfig(
        "doubao", "豆包", "https://www.doubao.com/chat/",
        new_chat_texts=["新对话", "开启新对话", "新建对话"],
        input_selectors=["textarea", "[contenteditable='true']", "[role='textbox']"],
        send_texts=["发送", "Send"],
        answer_selectors=["[data-testid='message_text_content']", "[data-testid*='message_text']",
                          ".flow-markdown-body", ".markdown", "[class*='markdown']", "[class*='message']"],
    ),
    "deepseek": EngineConfig(
        "deepseek", "DeepSeek", "https://chat.deepseek.com/",
        new_chat_texts=["开启新对话", "新对话", "New chat"],
        input_selectors=["textarea#chat-input", "textarea", "[contenteditable='true']"],
        send_texts=["发送", "Send"],
        answer_selectors=[".ds-markdown", ".markdown", "[class*='markdown']", "[class*='message']"],
    ),
    "kimi": EngineConfig(
        "kimi", "Kimi", "https://www.kimi.com/",
        new_chat_texts=["新对话", "开启新对话", "新建对话"],
        input_selectors=["[contenteditable='true']", "textarea", "[role='textbox']"],
        send_texts=["发送", "Send"],
        answer_selectors=[".markdown", "[class*='markdown']", "[class*='segment-content']", "[class*='message']"],
    ),
    "yuanbao": EngineConfig(
        "yuanbao", "腾讯元宝", "https://yuanbao.tencent.com/chat/",
        new_chat_texts=["新建对话", "新对话", "开启新对话"],
        input_selectors=["textarea", "[contenteditable='true']", "[role='textbox']"],
        send_texts=["发送", "Send"],
        answer_selectors=["[class*='markdown']", "[class*='message']", "[class*='answer']", "[class*='agent-chat__bubble']"],
    ),
    "wenxiaoyan": EngineConfig(
        "wenxiaoyan", "文小言", "https://yiyan.baidu.com/",
        new_chat_texts=["新建对话", "新对话", "开启新对话"],
        input_selectors=["textarea", "[contenteditable='true']", "[role='textbox']"],
        send_texts=["发送", "Send"],
        answer_selectors=["[class*='markdown']", "[class*='message']", "[class*='answer']", ".markdown-body"],
    ),
}
DEFAULT_ENGINES = ["doubao", "deepseek", "kimi"]


class SamplerError(RuntimeError):
    """采样可预期错误。"""


class BrowserError(SamplerError):
    """agent-browser 调用失败。"""


class LoginRequired(SamplerError):
    """需要人工登录/验证码/风控验证。"""


class AnswerTimeout(SamplerError):
    """等待回答超时。"""


def locate_browser() -> str:
    """定位 agent-browser（同 paocong：优先原生 exe，兼容 .cmd/.ps1）。"""
    for name in ("agent-browser.exe", "agent-browser"):
        found = shutil.which(name)
        if found:
            return found
    for name in ("agent-browser.cmd", "agent-browser.ps1"):
        found = shutil.which(name)
        if found:
            return found
    raise BrowserError("未找到 agent-browser，请先安装 Node 版 agent-browser 并加入 PATH（参考 paocong README）")


def _js_lit(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def build_js_new_chat(cfg: EngineConfig) -> str:
    return """(() => {
  const texts = __TEXTS__;
  function visible(el) { if (!el) return false; const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden'; }
  const els = Array.from(document.querySelectorAll('button,a,[role="button"],div,span'));
  for (const b of els) {
    const t = (b.innerText || b.getAttribute('aria-label') || '').trim();
    const first = t.split('\n')[0].trim();
    if (!first || first.length > 24) continue;
    if (texts.some(x => first === x || t === x || first.includes(x)) && visible(b)) {
      try { b.click(); return {clicked: true, text: t}; } catch(e) {}
    }
  }
  return {clicked: false};
})()""".replace("__TEXTS__", _js_lit(cfg.new_chat_texts))


def build_js_ask(cfg: EngineConfig, question: str) -> str:
    return """(() => {
  const inputSels = __INPUT_SELS__;
  function visible(el) { if (!el) return false; const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden'; }
  function findInput() {
    for (const sel of inputSels) {
      for (const el of document.querySelectorAll(sel)) {
        if (!visible(el)) continue;
        if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT' || el.isContentEditable || el.getAttribute('role') === 'textbox') return el;
      }
    }
    return null;
  }
  const el = findInput();
  if (!el) {
    return {ok: false, reason: 'input_not_found', url: location.href, title: document.title, body: (document.body ? document.body.innerText : '').slice(0, 1200)};
  }
  try { el.scrollIntoView({block: 'center'}); } catch(e) {}
  el.focus();
  const text = __QUESTION__;
  if (el.isContentEditable) {
    let inserted = false;
    try { document.execCommand('selectAll'); document.execCommand('delete'); } catch(e) {}
    try { inserted = document.execCommand('insertText', false, text); } catch(e) { inserted = false; }
    if (!inserted || !(el.innerText || '').trim()) {
      el.textContent = text;
      el.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'insertText', data: text}));
    }
  } else {
    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value');
    if (setter && setter.set) setter.set.call(el, text); else el.value = text;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
  }
  return {ok: true, url: location.href, title: document.title};
})()""".replace("__INPUT_SELS__", _js_lit(cfg.input_selectors)) \
    .replace("__QUESTION__", _js_lit(question))


def build_js_send(cfg: EngineConfig) -> str:
    """点击发送按钮（输入文本后按钮可能异步出现，所以单独调用并重试）。"""
    return """(() => {
  const sendTexts = __SEND_TEXTS__;
  function visible(el) { if (!el) return false; const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden'; }
  const els = Array.from(document.querySelectorAll('button,[role="button"],[data-testid*="send"]'));
  for (const b of els) {
    if (!visible(b) || b.disabled) continue;
    const t = (b.innerText || b.getAttribute('aria-label') || b.getAttribute('title') || '').trim();
    const tid = (b.getAttribute('data-testid') || '').toLowerCase();
    const hit = sendTexts.some(x => t === x || t.includes(x)) || tid.includes('send');
    if (hit) {
      try { b.click(); return {clicked: true, text: t, testid: tid}; } catch(e) {}
    }
  }
  return {clicked: false};
})()""".replace("__SEND_TEXTS__", _js_lit(cfg.send_texts))


def build_js_extract(cfg: EngineConfig, question: str) -> str:
    return """(() => {
  const sels = __ANSWER_SELS__;
  const question = __QUESTION__;
  function visible(el) { if (!el) return false; const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden'; }
  function norm(s) { return (s || '').replace(/\\s+/g, ' ').trim(); }
  const found = [];
  for (const sel of sels) {
    for (const el of document.querySelectorAll(sel)) {
      if (!visible(el)) continue;
      const t = norm(el.innerText || el.textContent || '');
      if (t.length < 10) continue;
      found.push({el: el, t: t});
    }
  }
  let best = null;
  for (const x of found) {
    let t = x.t;
    if (question && t.startsWith(question)) t = t.slice(question.length).trim();
    if (t.length < 10) continue;
    if (!best || t.length > best.t.length) best = {el: x.el, t: t};
  }
  const bodyText = norm(document.body ? document.body.innerText : '');
  const loginHint = /扫码登录|请先登录|登录后|验证码|安全验证|人机验证|拖动滑块|滑块验证|账号登录/.test(bodyText) || /from_logout|[?&]login=|[/]login/i.test(location.href);
  let fallback = false;
  if (!best && bodyText && !loginHint) {
    let t = bodyText;
    if (question && t.includes(question)) t = t.split(question).pop().trim();
    if (t.length >= 30) { best = {el: document.body, t: t}; fallback = true; }
  }
  const links = [];
  if (best && best.el) {
    for (const a of best.el.querySelectorAll('a[href^="http"]')) {
      const u = a.href || '';
      if (u && links.length < 30 && !links.some(x => x.url === u)) {
        links.push({url: u, title: norm(a.innerText || a.getAttribute('title') || '').slice(0, 200)});
      }
    }
  }
  const generating = /停止生成|停止回答|Stop generating|正在生成|正在思考|思考中/.test(bodyText);
  return {found: !!best, text: best ? best.t : '', citations: links, generating: generating, login_hint: loginHint, fallback: fallback, url: location.href, title: document.title};
})()""".replace("__ANSWER_SELS__", _js_lit(cfg.answer_selectors)) \
    .replace("__QUESTION__", _js_lit(question))


class AgentBrowser:
    """agent-browser CLI 封装（同 paocong：参数列表、--json 解析、超时/关闭）。"""

    def __init__(self, session: str = "", headed: bool = True, profile_dir: str = "",
                 chrome_path: str = "", timeout: int = 90, cwd: str = ""):
        self.exe = locate_browser()
        self.session = session or ("geo-sampler-" + uuid.uuid4().hex[:8])
        self.args = [self.exe, "--session", self.session, "--json"]
        self.launch = []
        if headed:
            self.launch.append("--headed")
        if profile_dir:
            self.launch += ["--profile", str(profile_dir)]
        if chrome_path:
            self.launch += ["--executable-path", str(chrome_path)]
        self.timeout = timeout
        self.cwd = cwd or str(ROOT)

    def _command(self, args: list) -> list:
        cmd = [*self.args, *self.launch, *args]
        low = self.exe.lower()
        if low.endswith((".cmd", ".bat")):
            cmd = [os.environ.get("COMSPEC", "cmd.exe"), "/c", *cmd]
        elif low.endswith(".ps1"):
            cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", *cmd]
        return cmd

    def _run(self, args: list, timeout: int = None):
        cmd = self._command(args)
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=timeout or self.timeout,
                                  cwd=self.cwd, creationflags=0x08000000 if os.name == "nt" else 0)
        except subprocess.TimeoutExpired as e:
            raise BrowserError(f"agent-browser 超时（{args[0]}）") from e
        raw = (proc.stdout or "").strip()
        payload = None
        try:
            payload = json.loads(raw)
        except Exception:
            for line in reversed(raw.splitlines()):
                try:
                    payload = json.loads(line)
                    break
                except Exception:
                    continue
        if not isinstance(payload, dict):
            err = (proc.stderr or raw or "").strip()[:300]
            raise BrowserError(f"agent-browser 未返回 JSON（{args[0]}）：{err}")
        if payload.get("success") is False:
            err = payload.get("error") or payload.get("message") or (proc.stderr or "")[:300]
            raise BrowserError(f"agent-browser 执行 {args[0]} 失败：{err}")
        return payload.get("data") or {}

    def open(self, url: str):
        return self._run(["open", url])

    def eval_js(self, js: str):
        b64 = base64.b64encode(js.encode("utf-8")).decode("ascii")
        data = self._run(["eval", "-b", b64], timeout=min(self.timeout, 60))
        return data.get("result") if isinstance(data, dict) else data

    def press(self, key: str):
        return self._run(["press", key], timeout=30)

    def screenshot(self, path: str):
        return self._run(["screenshot", str(path)], timeout=60)

    def close(self):
        try:
            return self._run(["close"], timeout=20)
        except Exception:
            return None


def format_citations(citations) -> str:
    """把提取到的 [{url,title}] 转成 API 需要的每行 站点|标题|链接|备注。"""
    lines, seen = [], set()
    for c in citations or []:
        if not isinstance(c, dict):
            continue
        u = str(c.get("url") or "").strip()
        if not u or u in seen:
            continue
        seen.add(u)
        try:
            site = urlparse(u).netloc
        except Exception:
            site = ""
        title = re.sub(r"\s+", " ", str(c.get("title") or "")).strip()[:200]
        lines.append(f"{site}|{title}|{u}|sampler")
    return "\n".join(lines[:20])


def build_matrix(questions: list, engine_keys: list, repeats: int) -> list:
    """任务矩阵：引擎（豆包优先）→ 问题 → 第 1..N 次采样。"""
    matrix = []
    for ek in engine_keys:
        if ek not in ENGINES:
            raise ValueError(f"未知引擎：{ek}（可选：{'/'.join(ENGINES)}）")
        cfg = ENGINES[ek]
        for q in questions:
            for i in range(1, int(repeats) + 1):
                matrix.append({"engine": ek, "engine_name": cfg.name, "question_id": q.get("id"),
                               "question": q.get("question") or q.get("question_text") or "", "sample_index": i})
    return matrix


def fetch_questions(client, product_id: int, question_ids=None, key_only: bool = True,
                    limit: int = 0) -> list:
    resp = client.get(f"/api/products/{int(product_id)}/questions")
    resp.raise_for_status()
    data = resp.json() or {}
    qs = data.get("questions") or []
    if question_ids:
        wanted = {int(x) for x in question_ids}
        qs = [q for q in qs if int(q.get("id")) in wanted]
    if key_only:
        keys = [q for q in qs if q.get("is_key")]
        if keys:
            qs = keys
    qs = [q for q in qs if (q.get("question") or "").strip()]
    if limit and limit > 0:
        qs = qs[: int(limit)]
    return qs


def make_run_payload(product_id: int, question: dict, engine_key: str, sample_index: int,
                     answer: str, citations: list, phase: str = "baseline",
                     test_batch: str = "", search_enabled: bool = True) -> dict:
    return {
        "engine": ENGINES[engine_key].name,
        "question": question.get("question") or question.get("question_text") or "",
        "answer": answer,
        "citations": format_citations(citations),
        "product_id": int(product_id),
        "question_id": question.get("id"),
        "phase": phase or "baseline",
        "test_batch": test_batch or "",
        "source": "sampler",
        "search_enabled": bool(search_enabled),
        "sample_index": int(sample_index),
    }


def post_run(client, payload: dict) -> dict:
    resp = client.post("/api/ai-analysis/runs", json=payload)
    resp.raise_for_status()
    return resp.json()


def new_chat(browser, cfg: EngineConfig, sleep_fn=time.sleep):
    browser.open(cfg.url)
    sleep_fn(2.0)
    try:
        browser.eval_js(build_js_new_chat(cfg))
    except BrowserError:
        pass
    sleep_fn(1.0)


def ask_question(browser, cfg: EngineConfig, question: str, sleep_fn=time.sleep):
    res = browser.eval_js(build_js_ask(cfg, question))
    if not isinstance(res, dict) or not res.get("ok"):
        body = str((res or {}).get("body") or "") if isinstance(res, dict) else ""
        if re.search(r"登录|验证码|安全验证|滑块|人机验证|验证", body):
            raise LoginRequired("需要登录或通过验证码/风控验证")
        raise SamplerError("input_not_found（未找到输入框，可能是登录页/页面改版）")
    clicked = False
    for _ in range(8):
        sleep_fn(0.5)
        try:
            sres = browser.eval_js(build_js_send(cfg))
        except BrowserError:
            sres = None
        if isinstance(sres, dict) and sres.get("clicked"):
            clicked = True
            break
    if not clicked:
        browser.press("Enter")
    return res


def wait_answer(browser, cfg: EngineConfig, question: str, timeout: int = 180,
                interval: float = 2.0, stable_checks: int = 3, sleep_fn=time.sleep) -> dict:
    start = time.time()
    last = None
    stable = 0
    last_data = {}
    while time.time() - start < timeout:
        try:
            data = browser.eval_js(build_js_extract(cfg, question))
        except BrowserError:
            data = None
        if isinstance(data, dict):
            last_data = data
            if data.get("login_hint") and (not data.get("found") or data.get("fallback")):
                raise LoginRequired("页面出现登录/验证码/安全验证")
            if data.get("found"):
                text = str(data.get("text") or "").strip()
                if text and not data.get("generating"):
                    if last is not None and text == last:
                        stable += 1
                    else:
                        stable = 0
                    last = text
                    if stable >= stable_checks:
                        return {**data, "text": text}
                else:
                    stable = 0
                    last = text
        sleep_fn(interval)
    raise AnswerTimeout(f"等待回答超时（{timeout}s），最后状态：{str(last_data)[:200]}")


def _default_interactive(headed: bool) -> bool:
    return bool(headed)


def run_sampler(product_id: int, question_ids=None, engines=None, repeats: int = 3,
                phase: str = "baseline", base_url: str = "http://127.0.0.1:16688",
                key_only: bool = True, test_batch: str = "", headed: bool = True,
                profile_dir: str = "", chrome_path: str = "", output_dir: str = "",
                dry_run: bool = False, limit_questions: int = 0, timeout: int = 180,
                interval: float = 2.0, gap: float = 2.0, interactive=None,
                browser_factory=None, client=None, sleep_fn=time.sleep, log=print) -> dict:
    """采样主函数（可注入 browser_factory/client/sleep_fn 便于测试）。"""
    engine_keys = [x.strip() for x in (engines or DEFAULT_ENGINES) if str(x).strip()]
    if not engine_keys:
        engine_keys = list(DEFAULT_ENGINES)
    for ek in engine_keys:
        if ek not in ENGINES:
            raise ValueError(f"未知引擎：{ek}（可选：{'/'.join(ENGINES)}）")
    repeats = max(1, min(9, int(repeats or 1)))
    own_client = client is None
    if own_client:
        client = httpx.Client(base_url=base_url.rstrip("/"), timeout=60, trust_env=False)
    try:
        questions = fetch_questions(client, product_id, question_ids=question_ids,
                                    key_only=key_only, limit=limit_questions)
        if not questions:
            raise SamplerError("没有可采样的用户问题：请先在问题库添加/挖掘问题，或检查 --question-ids")
        matrix = build_matrix(questions, engine_keys, repeats)
        test_batch = test_batch or ("sampler-" + time.strftime("%Y%m%d-%H%M%S"))
        batch_dir = Path(output_dir) if output_dir else (ROOT / "data" / "sampler_output" / test_batch)
        summary_base = {
            "product_id": int(product_id), "test_batch": test_batch, "phase": phase,
            "engines": engine_keys, "repeats": repeats, "questions": len(questions),
            "total": len(matrix), "matrix": matrix,
        }
        if dry_run:
            log(json.dumps(summary_base, ensure_ascii=False, indent=2))
            return {"dry_run": True, **summary_base}
        batch_dir.mkdir(parents=True, exist_ok=True)
        if interactive is None:
            interactive = _default_interactive(headed)
        factory = browser_factory or AgentBrowser
        results = []
        ok_n = fail_n = 0
        for ek in engine_keys:
            cfg = ENGINES[ek]
            items = [m for m in matrix if m["engine"] == ek]
            browser = None
            try:
                browser = factory(session="geo-%s-%s" % (ek, test_batch[-6:]), headed=headed,
                                  profile_dir=profile_dir or str(ROOT / "data" / "sampler-profile"),
                                  chrome_path=chrome_path, timeout=timeout) if browser_factory is None else browser_factory()
                for m in items:
                    q = next((x for x in questions if x.get("id") == m["question_id"]), None) or {"question": m["question"]}
                    attempt, done = 0, False
                    while attempt < 2 and not done:
                        try:
                            new_chat(browser, cfg, sleep_fn=sleep_fn)
                            ask_question(browser, cfg, m["question"], sleep_fn=sleep_fn)
                            data = wait_answer(browser, cfg, m["question"], timeout=timeout,
                                               interval=interval, sleep_fn=sleep_fn)
                            shot = batch_dir / ("%s-q%s-s%s.png" % (ek, m.get("question_id"), m["sample_index"]))
                            try:
                                browser.screenshot(str(shot))
                            except Exception:
                                pass
                            payload = make_run_payload(int(product_id), q, ek, m["sample_index"],
                                                       data.get("text") or "", data.get("citations") or [],
                                                       phase=phase, test_batch=test_batch)
                            run = post_run(client, payload)
                            results.append({"engine": ek, "question_id": m.get("question_id"),
                                            "sample_index": m["sample_index"], "ok": True,
                                            "run_id": run.get("id"), "answer_len": len(payload["answer"]),
                                            "citations": len(data.get("citations") or []),
                                            "screenshot": str(shot), "fallback": bool(data.get("fallback"))})
                            ok_n += 1
                            done = True
                        except LoginRequired as e:
                            if interactive and attempt == 0:
                                log(f"[{cfg.name}] 需要登录/验证：请在弹出的浏览器中人工完成后按 Enter 继续…")
                                try:
                                    input()
                                except EOFError:
                                    pass
                                attempt += 1
                                continue
                            results.append({"engine": ek, "question_id": m.get("question_id"),
                                            "sample_index": m["sample_index"], "ok": False,
                                            "error": "login_required"})
                            fail_n += 1
                            done = True
                        except (SamplerError, httpx.HTTPError, ValueError) as e:
                            results.append({"engine": ek, "question_id": m.get("question_id"),
                                            "sample_index": m["sample_index"], "ok": False,
                                            "error": type(e).__name__ + ": " + str(e)[:300]})
                            fail_n += 1
                            done = True
                        except Exception as e:
                            results.append({"engine": ek, "question_id": m.get("question_id"),
                                            "sample_index": m["sample_index"], "ok": False,
                                            "error": type(e).__name__ + ": " + str(e)[:300]})
                            fail_n += 1
                            done = True
                    if gap:
                        sleep_fn(gap)
            except Exception as e:
                for m in items:
                    if not any(r.get("engine") == ek and r.get("question_id") == m.get("question_id")
                               and r.get("sample_index") == m["sample_index"] for r in results):
                        results.append({"engine": ek, "question_id": m.get("question_id"),
                                        "sample_index": m["sample_index"], "ok": False,
                                        "error": type(e).__name__ + ": " + str(e)[:300]})
                        fail_n += 1
            finally:
                if browser is not None:
                    try:
                        browser.close()
                    except Exception:
                        pass
            log(f"[{cfg.name}] 完成：成功 {sum(1 for r in results if r.get('engine') == ek and r.get('ok'))} / {len(items)}")
        summary = {**summary_base, "success": ok_n, "failed": fail_n,
                   "output_dir": str(batch_dir), "results": results}
        try:
            (batch_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        return summary
    finally:
        if own_client:
            client.close()


def _parse_args(argv=None):
    p = argparse.ArgumentParser(description="GEO 国内 AI 引擎自动采样 worker（豆包优先）")
    p.add_argument("--product-id", type=int, default=0)
    p.add_argument("--question-ids", default="", help="逗号分隔的问题 id；留空=按 --key-only 取")
    p.add_argument("--engines", default=",".join(DEFAULT_ENGINES), help="默认 doubao,deepseek,kimi")
    p.add_argument("--repeats", type=int, default=3, help="每问题每引擎重复采样次数（1~9）")
    p.add_argument("--phase", default="baseline", choices=["baseline", "post", "adhoc"])
    p.add_argument("--base-url", default=os.getenv("GEO_BASE_URL", "http://127.0.0.1:16688"))
    p.add_argument("--all-questions", action="store_true", help="不只看重点问题（默认优先重点问题）")
    p.add_argument("--test-batch", default="")
    p.add_argument("--headed", action="store_true", help="有头模式（首次登录/验证码用；默认无头）")
    p.add_argument("--profile-dir", default="")
    p.add_argument("--chrome-path", default=os.getenv("GEO_CHROME_PATH", ""))
    p.add_argument("--output-dir", default="")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--limit-questions", type=int, default=0)
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--interval", type=float, default=2.0)
    p.add_argument("--gap", type=float, default=2.0)
    p.add_argument("--no-interactive", action="store_true")
    p.add_argument("--list-engines", action="store_true")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = _parse_args(argv)
    if args.list_engines:
        for k, c in ENGINES.items():
            print(f"{k}\t{c.name}\t{c.url}")
        return 0
    if not args.product_id:
        print("请传 --product-id（或用 --list-engines 查看引擎）", file=sys.stderr)
        return 2
    qids = [int(x) for x in args.question_ids.split(",") if str(x).strip().isdigit()]
    engines = [x.strip() for x in args.engines.split(",") if x.strip()]
    headed = args.headed
    interactive = None if not args.no_interactive else False
    try:
        summary = run_sampler(
            product_id=args.product_id, question_ids=qids, engines=engines, repeats=args.repeats,
            phase=args.phase, base_url=args.base_url, key_only=not args.all_questions,
            test_batch=args.test_batch, headed=headed, profile_dir=args.profile_dir,
            chrome_path=args.chrome_path, output_dir=args.output_dir, dry_run=args.dry_run,
            limit_questions=args.limit_questions, timeout=args.timeout, interval=args.interval,
            gap=args.gap, interactive=interactive)
    except KeyboardInterrupt:
        print("已中断（已完成的结果保留在 output_dir）")
        return 130
    except Exception as e:
        print(f"采样失败：{e}", file=sys.stderr)
        return 1
    if summary.get("dry_run"):
        return 0
    print(json.dumps({k: summary.get(k) for k in ("test_batch", "total", "success", "failed", "output_dir")},
                     ensure_ascii=False))
    return 0 if summary.get("failed", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
