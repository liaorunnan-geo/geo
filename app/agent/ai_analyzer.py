# -*- coding: utf-8 -*-
"""AI 推荐分析 Agent（模块三，v0.7）。

- 结构化解析 AI 回答：推荐品牌型号 / 推荐原因 / 引用来源 / 参数证据 / 我方缺失信息
- **分别统计**：品牌提及、商品型号提及、正向推荐、负面提及、首位推荐、官方内容引用、商品参数准确率
- 引用来源只认录入的原始回答与真实引用链接；LLM 自行生成的链接/条目一律丢弃，不进入引用统计
"""
import json
import re
from urllib.parse import urlparse

from ..models import Product
from . import factlib, llm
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
2. citations **只能**从【引用网页】列表中选择/补充 note，严禁输出列表以外的链接或标题；note 写该来源提供的参数/证据。
3. evidence 的 detail 必须来自回答或引用原文的具体数值，不许推测。
4. our_mentioned 判断依据 = 我方产品的品牌+型号是否同时出现在回答中（只出现同品牌其他型号不算）。
5. missing_info 针对「我方产品 vs AI 的推荐依据/引用证据」的差距写具体条目。"""

OFFICIAL_BRAND_DOMAINS = {
    "美的": ("midea.cn", "midea.com", "midea.com.cn"),
    "格力": ("gree.com", "gree.cn"),
    "小米": ("mi.com",), "米家": ("mi.com",),
    "艾美特": ("airmate.com", "airmate.cn"),
    "戴森": ("dyson.com", "dyson.cn"),
    "松下": ("panasonic.cn", "panasonic.com"),
    "飞利浦": ("philips.com", "philips.com.cn"),
    "海尔": ("haier.com",),
    "奥克斯": ("aux.com", "auxgroup.com"),
    "苏泊尔": ("supor.com",),
    "先锋": ("singfun.com",),
    "澳柯玛": ("aucma.com",),
    "康佳": ("konka.com",),
    "长虹": ("changhong.com",),
    "志高": ("chigo.com",),
    "荣事达": ("royalstar.com",),
}
OFFICIAL_SITE_KEYWORDS = ("官网", "官方网站", "官方商城", "官方旗舰店", "官方参数", "官方规格", "官方售价")

# 负面 / 正向表述（按句判断，针对目标型号）
NEGATIVE_PHRASES = (
    "不推荐", "不建议", "别买", "不要买", "不建议购买", "避雷", "慎选", "别选", "不划算", "不值得",
    "缺点", "差评", "翻车", "后悔", "不行", "不适合", "太吵", "很吵", "噪音大", "不静音", "不好用",
    "不建议入手", "不怎么样", "较差", "不如", "溢价", "智商税",
)
POSITIVE_PHRASES = (
    "推荐", "值得买", "值得入手", "值得", "首选", "可以考虑", "适合", "不错", "好评", "性价比高",
    "表现不错", "优点", "口碑不错", "值得考虑", "比较推荐", "入手",
)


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
        try:
            rank = int(r.get("rank")) if r.get("rank") is not None else i + 1
        except Exception:
            rank = i + 1
        recs.append({
            "rank": rank,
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


# ---------------------------------------------------------------- 引用来源净化（禁止 LLM 编造链接）

def sanitize_citations(citations, answer: str = "") -> list:
    """只保留录入的真实引用（有效 http(s) 链接或站点+标题），去重；不含 LLM 新增项。"""
    out, seen = [], set()
    for c in citations or []:
        if not isinstance(c, dict):
            continue
        site = str(c.get("site") or "").strip()[:80]
        title = str(c.get("title") or "").strip()[:300]
        url = str(c.get("url") or "").strip()[:1024]
        note = str(c.get("note") or "").strip()[:400]
        if url:
            if not re.match(r"^https?://", url, re.I):
                continue  # 非真实链接（无效协议）不计入
        else:
            if not (site and title):
                continue
        key = (url or "") + "|" + site + "|" + title
        if key in seen:
            continue
        seen.add(key)
        out.append({"site": site, "title": title, "url": url, "note": note})
    return out


def _merge_citations_notes(real_citations: list, llm_citations: list):
    """以录入引用清单为准，只用 LLM 结果匹配补充 note；**绝不追加 LLM 自造引用**。"""
    merged = []
    dropped = 0
    used = set()
    for c in real_citations:
        item = dict(c)
        note = item.get("note", "")
        for i, lc in enumerate(llm_citations or []):
            if i in used:
                continue
            hit = (lc.get("url") and item.get("url") and lc["url"] == item["url"]) or \
                  (item.get("title") and lc.get("title") and lc["title"] == item["title"]) or \
                  (not item.get("url") and item.get("site") and lc.get("site") == item.get("site")
                   and lc.get("title") == item.get("title"))
            if hit:
                used.add(i)
                if lc.get("note") and not note:
                    note = lc["note"]
                break
        item["note"] = note
        merged.append(item)
    for i, lc in enumerate(llm_citations or []):
        if i not in used and (lc.get("url") or lc.get("title")):
            dropped += 1
    return merged, dropped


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
    merged, dropped = _merge_citations_notes(citations, out.get("citations") or [])
    out["citations"] = merged
    out["llm_citations_dropped"] = dropped
    return out


def _fallback(engine: str, question: str, answer: str, citations: list, product) -> dict:
    from .extractor import BRANDS

    brands = sorted({b for b in BRANDS if b in (answer or "")})
    mentioned = False
    comment = "未提及"
    if product is not None:
        model = (product.model or "").strip()
        brand = (product.brand or "").strip()
        model_hit = bool(model) and _target_model_mentioned(answer or "", model)
        brand_hit = bool(brand) and brand.lower() in (answer or "").lower()
        mentioned = model_hit and brand_hit if brand else model_hit
        if mentioned:
            comment = f"回答中出现了「{product.brand} {product.model}」相关字样"
        elif brand_hit:
            comment = f"回答仅出现品牌「{brand}」，未提及目标型号「{model}」"
    return {
        "recommendations": [],
        "why": [],
        "citations": list(citations or []),
        "evidence": [],
        "our_mentioned": mentioned,
        "our_comment": comment,
        "missing_info": [],
        "brands": brands,
        "llm_citations_dropped": 0,
    }


# ---------------------------------------------------------------- 指标统计

def _model_re(model: str):
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(model) + r"(?![A-Za-z0-9])", re.I)


def _target_model_mentioned(text: str, model: str) -> bool:
    m = (model or "").strip()
    if not m:
        return False
    return bool(_model_re(m).search(text or ""))


def _sentences(text: str) -> list:
    parts = re.split(r"(?<=[。！？!?；;\n])", text or "")
    return [p.strip() for p in parts if p and p.strip()]


def _rec_matches_target(rec: dict, brand: str, model: str) -> bool:
    if not model:
        return False
    rb, rm = str(rec.get("brand") or ""), str(rec.get("model") or "")
    model_hit = _target_model_mentioned(rm, model) or (model.lower() in rm.lower() and len(model) >= 2)
    if not model_hit:
        return False
    if brand:
        return brand.lower() in rb.lower() or brand.lower() in rm.lower()
    return True


def _contains_negative(sentence: str) -> bool:
    return any(p in sentence for p in NEGATIVE_PHRASES)


def _contains_positive(sentence: str) -> bool:
    if _contains_negative(sentence):
        return False
    for p in POSITIVE_PHRASES:
        idx = sentence.find(p)
        while idx != -1:
            before = sentence[max(0, idx - 2):idx]
            if "不" not in before and "别" not in before and "非" not in before:
                return True
            idx = sentence.find(p, idx + 1)
    return False


def is_official_citation(c: dict, product) -> bool:
    site = str(c.get("site") or "")
    title = str(c.get("title") or "")
    url = str(c.get("url") or "")
    if any(k in site or k in title for k in OFFICIAL_SITE_KEYWORDS):
        return True
    host = ""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    if host:
        brand = (getattr(product, "brand", "") or "").strip() if product is not None else ""
        domains = list(OFFICIAL_BRAND_DOMAINS.get(brand, []))
        for d in domains:
            if host == d or host.endswith("." + d):
                return True
    return False


def _target_param_claims(answer: str, model: str) -> list:
    """抽取回答中「目标型号所在句」里的商品参数陈述。"""
    claims = []
    for sent in _sentences(answer):
        if not _target_model_mentioned(sent, model):
            continue
        for cl in factlib.iter_numeric_claims(sent):
            clause = factlib.clause_around(sent, cl["start"], cl["end"])
            ctx = clause
            if cl["unit"] == "元":
                # 只有明确售价语境才算商品参数；预算/电费/优惠不算
                if re.search(r"预算|以内|以下|左右|不超过|电费|电价|优惠|立减|券", sent):
                    continue
                if not re.search(r"售价|价格|到手价|定价|官方价|仅需|只要|报价", ctx):
                    continue
            hints = factlib.key_hint_from_context(ctx)
            if cl["unit"] == "元":
                hints = ("售价",)
            cl["hint_keys"] = hints
            cl["condition"] = factlib.extract_condition_hint(ctx)
            claims.append(cl)
    return claims


def compute_metrics(product, answer: str, analysis: dict, citations: list) -> dict:
    """计算单条 AI 回答的 7 项指标（见 docs/requirements-v0.7-refactor.md 第 5 节）。"""
    answer = answer or ""
    brand = str(getattr(product, "brand", "") or "").strip() if product is not None else ""
    model = str(getattr(product, "model", "") or "").strip() if product is not None else ""
    recs = analysis.get("recommendations") or []

    brand_mentioned = bool(brand) and brand.lower() in answer.lower()
    model_mentioned = _target_model_mentioned(answer, model)

    target_sents = [s for s in _sentences(answer) if _target_model_mentioned(s, model)]
    negative_mentioned = any(_contains_negative(s) for s in target_sents)

    rec_hit = any(_rec_matches_target(r, brand, model) for r in recs)
    positive_recommendation = bool(not negative_mentioned and (
        rec_hit or any(_contains_positive(s) for s in target_sents)
    )) if model else False

    first_recommendation = False
    if model and recs and not negative_mentioned:
        try:
            ordered = sorted(recs, key=lambda r: int(r.get("rank") or 9999))
        except Exception:
            ordered = list(recs)
        first_recommendation = bool(ordered and _rec_matches_target(ordered[0], brand, model))

    official_count = sum(1 for c in (citations or []) if is_official_citation(c, product))
    official_cited = official_count > 0

    # 商品参数准确率
    facts = factlib.build_verified_facts(product) if product is not None else []
    claims = _target_param_claims(answer, model) if model else []
    correct = 0
    for cl in claims:
        matched = factlib.match_claim_to_facts(cl, facts)
        if cl.get("hint_keys"):
            matched = [f for f in matched if factlib.fact_key_matches_hint(f.get("key", ""), cl["hint_keys"])]
        if cl.get("condition"):
            matched = [f for f in matched if factlib.condition_matches(cl["condition"], f.get("test_conditions", ""))]
        if matched:
            correct += 1
    total_claims = len(claims)
    accuracy = round(correct / total_claims, 4) if total_claims else None

    return {
        "target_brand": brand,
        "target_model": model,
        "brand_mentioned": bool(brand_mentioned),
        "model_mentioned": bool(model_mentioned),
        "positive_recommendation": bool(positive_recommendation),
        "negative_mentioned": bool(negative_mentioned),
        "first_recommendation": bool(first_recommendation),
        "official_cited": bool(official_cited),
        "official_citation_count": official_count,
        "citation_count": len(citations or []),
        "param_accuracy": accuracy,
        "param_claims_total": total_claims,
        "param_claims_correct": correct,
    }


def analyze(engine: str, question: str, answer: str, citations: list, product) -> dict:
    """返回解析后的结构化字典（含 metrics）；失败自动规则兜底，一定不抛异常给调用方。"""
    clean_cites = sanitize_citations(citations, answer)
    if llm.llm_configured():
        try:
            out = llm_analyze(engine, question, answer, clean_cites, product)
        except Exception:
            out = _fallback(engine, question, answer, clean_cites, product)
    else:
        out = _fallback(engine, question, answer, clean_cites, product)
    out["citations"] = clean_cites
    metrics = compute_metrics(product, answer, out, clean_cites)
    out["metrics"] = metrics
    out["our_mentioned"] = metrics["model_mentioned"]
    if product is not None and not out.get("our_comment"):
        out["our_comment"] = "未提及" if not metrics["model_mentioned"] else f"提及目标型号 {metrics['target_model']}"
    return out
