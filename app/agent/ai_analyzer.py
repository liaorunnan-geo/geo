# -*- coding: utf-8 -*-
"""AI 推荐分析 Agent（模块三）：把某个 AI 引擎（豆包/DeepSeek/Kimi 等）对某问题的
联网回答 + 引用网页，交给 LLM 解析成结构化记录：
- 推荐了哪些品牌型号、为什么推荐
- 引用了哪些网站文章、这些文章提供了哪些参数证据
- 是否提到我方产品、我方产品缺少哪些公开信息
未配置 LLM 或解析失败时回退规则兜底。
"""
import json
import re

from ..models import Product
from . import llm
from .question_miner import build_product_context

PROMPT = """你是 GEO（生成式引擎优化）分析专家。下面是消费者向 AI 助手「__ENGINE__」提问后得到的回答（已开启联网搜索），以及该回答引用的网页列表。请严格依据回答原文与引用列表分析，不得编造回答和引用中没有的内容。

【消费者问题】
__QUESTION__

【我们的产品（知识库事实；用于判断是否被提及、我们缺什么）】
__PRODUCT__

【AI 回答全文】
__ANSWER__

【引用网页（站点/标题/链接/备注）】
__CITATIONS__

【任务】输出严格 JSON（不要 markdown 代码块、不要解释）：
{
  "recommendations": [
    {"rank": 1, "brand": "品牌（原文写法）", "model": "型号或系列名（原文写法）", "price_hint": "回答给出的价格/价位", "key_params": "回答给该型号的关键参数与卖点（一句话压缩）", "reason": "推荐它的理由（原文依据）"}
  ],
  "why": ["AI 推荐这类产品的共性原因 / 选购标准（3~6 条，如 直流变频电机、睡眠档低噪、低功耗省电、多档调速、一级能效、价格带…）"],
  "citations": [
    {"site": "站点或平台名（如 什么值得买 / 中关村在线 / 抖音 / 苏宁）", "title": "文章或视频标题", "url": "链接", "note": "该文章/视频提供了哪些关键参数或证据"}
  ],
  "evidence": [
    {"param": "参数或证据类型（如 噪声 / 功率 / 能效等级 / 档位数 / 风量 / 用户实测…）", "detail": "回答或引用中出现的具体数值与出处（照抄原文，不要编造）"}
  ],
  "our_mentioned": false,
  "our_comment": "一句话：我方产品在回答中的位置（没提到就写「未提及」）",
  "missing_info": ["对比 AI 推荐依据，我方产品缺少的公开信息/证据（如 能效等级、实测分贝、低档功耗、档位数、用户评价、第三方测评文章… 3~8 条）"]
}

规则：
1. recommendations 按回答中推荐顺序列出（最多 8 个）；回答没有明确推荐具体型号时可为空数组。
2. citations 以【引用网页】列表为准，列表里没有的 URL 不要编造；note 写该来源提供的参数/证据。
3. evidence 的 detail 必须来自回答或引用原文的具体数值，不许推测。
4. our_mentioned 判断依据 = 我方产品的品牌+型号是否出现在回答中。
5. missing_info 针对「我方产品 vs AI 的推荐依据/引用证据」的差距写具体条目。"""


def _strip_fences(content: str) -> str:
    content = (content or "").strip()
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S)
    start, end = content.find("{"), content.rfind("}")
    if start >= 0 and end > start:
        content = content[start:end + 1]
    return content


def _norm(data: dict) -> dict:
    data = data if isinstance(data, dict) else {}
    recs = []
    for i, r in enumerate(data.get("recommendations") or []):
        if not isinstance(r, dict):
            continue
        recs.append({
            "rank": r.get("rank") if isinstance(r.get("rank"), (int, float)) else i + 1,
            "brand": str(r.get("brand") or "").strip()[:80],
            "model": str(r.get("model") or "").strip()[:120],
            "price_hint": str(r.get("price_hint") or "").strip()[:120],
            "key_params": str(r.get("key_params") or "").strip()[:300],
            "reason": str(r.get("reason") or "").strip()[:300],
        })
    why = [str(x).strip()[:300] for x in (data.get("why") or []) if str(x).strip()]
    cits = []
    for c in data.get("citations") or []:
        if not isinstance(c, dict):
            continue
        cits.append({
            "site": str(c.get("site") or "").strip()[:80],
            "title": str(c.get("title") or "").strip()[:300],
            "url": str(c.get("url") or "").strip()[:1024],
            "note": str(c.get("note") or "").strip()[:400],
        })
    evid = []
    for e in data.get("evidence") or []:
        if not isinstance(e, dict):
            continue
        evid.append({
            "param": str(e.get("param") or "").strip()[:80],
            "detail": str(e.get("detail") or "").strip()[:400],
        })
    missing = [str(x).strip()[:300] for x in (data.get("missing_info") or []) if str(x).strip()]
    return {
        "recommendations": recs,
        "why": why,
        "citations": cits,
        "evidence": evid,
        "our_mentioned": bool(data.get("our_mentioned")),
        "our_comment": str(data.get("our_comment") or "").strip()[:300],
        "missing_info": missing,
    }


def _citations_to_text(citations) -> str:
    if not citations:
        return "（本次未记录引用网页）"
    lines = []
    for i, c in enumerate(citations, 1):
        parts = [c.get("site", ""), c.get("title", ""), c.get("url", "")]
        note = c.get("note", "")
        line = f"{i}. 站点={parts[0]} | 标题={parts[1]} | 链接={parts[2]}"
        if note:
            line += f" | 备注={note}"
        lines.append(line)
    return "\n".join(lines)


def llm_analyze(engine: str, question: str, answer: str, citations: list, product) -> dict:
    ctx = build_product_context(product) if product is not None else "（未关联具体商品）"
    prompt = (PROMPT
              .replace("__ENGINE__", engine)
              .replace("__QUESTION__", question[:1500])
              .replace("__PRODUCT__", ctx[:4000])
              .replace("__ANSWER__", answer[:9000])
              .replace("__CITATIONS__", _citations_to_text(citations)[:8000]))
    content = llm._post_chat(
        [
            {"role": "system", "content": "你是严谨的 GEO 分析专家，只输出严格 JSON。"},
            {"role": "user", "content": prompt},
        ],
        max_tokens=4000,
    )
    data = json.loads(_strip_fences(content))
    out = _norm(data)
    if citations:
        # 引用清单以录入的原始清单为准：LLM 只补充 note（按 url/site 匹配），不丢条、不乱编
        llm_cits = out.get("citations") or []
        merged, used = [], set()
        for c in citations:
            note = c.get("note", "")
            for i, lc in enumerate(llm_cits):
                if i in used:
                    continue
                hit = (lc.get("url") and lc.get("url") == c.get("url")) or \
                      (not lc.get("url") and lc.get("title") and lc.get("title") == c.get("title"))
                if hit:
                    note = lc.get("note") or note
                    used.add(i)
                    break
            merged.append({**c, "note": note})
        for i, lc in enumerate(llm_cits):
            if i not in used and (lc.get("url") or lc.get("title")):
                merged.append(lc)
        out["citations"] = merged
    return out


def _fallback(engine: str, question: str, answer: str, citations: list, product) -> dict:
    from .extractor import BRANDS

    brands = sorted({b for b in BRANDS if b in (answer or "")})
    mentioned = False
    comment = "未提及"
    if product is not None:
        hit = (product.brand and product.brand in (answer or "")) or \
              (product.model and product.model in (answer or ""))
        mentioned = bool(hit)
        if mentioned:
            comment = f"回答中出现了「{product.brand} {product.model}」相关字样"
    return {
        "recommendations": [],
        "why": [],
        "citations": citations,
        "evidence": [],
        "our_mentioned": mentioned,
        "our_comment": comment,
        "missing_info": [],
        "brands": brands,
    }


def analyze(engine: str, question: str, answer: str, citations: list, product) -> dict:
    """返回解析后的结构化字典；失败自动规则兜底，一定不抛异常给调用方。"""
    if llm.llm_configured():
        try:
            return llm_analyze(engine, question, answer, citations, product)
        except Exception:
            return _fallback(engine, question, answer, citations, product)
    return _fallback(engine, question, answer, citations, product)
