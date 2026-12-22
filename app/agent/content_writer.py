# -*- coding: utf-8 -*-
"""内容生产 Agent（模块四）。

流程：目标人群 → Agent 匹配适配平台（小红书 / 知乎 / 今日头条 / 抖音 / 什么值得买 / B站 / 公众号）
→ 基于商品知识库（唯一事实来源）+ 用户问题库（消费者会问 AI 的问题）
→ 按平台风格生成文章 + 事实核对（不编造参数/功能/数据）。
未配置 LLM 时回退规则模板。
"""
import json
import os
import re
from datetime import datetime

from ..db import SessionLocal
from ..models import CollectionJob, ContentArticle, Product, UserQuestion
from ..templates import (
    CATEGORIES,
    PERSONA_MAP,
    PERSONAS,
    PLATFORM_MAP,
    PLATFORMS,
)
from . import llm

# ---------------------------------------------------------------- 人群 → 平台匹配

PERSONA_KEYWORDS = [
    ("student", ["学生", "宿舍", "大学", "考研", "预算少", "穷学生", "校园"]),
    ("young_pro", ["白领", "上班", "独居", "租房", "年轻人", "青年", "单身", "情侣", "小户型"]),
    ("mom_family", ["宝妈", "妈妈", "家庭", "孩子", "宝宝", "儿童", "主妇", "母婴"]),
    ("senior", ["老年", "老人", "父母", "爸妈", "退休", "长辈", "中老年", "爷爷", "奶奶", "银发"]),
    ("value_buyer", ["性价比", "参数", "比价", "数码", "配置", "测评", "理性", "极客", "羊毛"]),
]


def match_persona_from_text(text: str) -> str:
    """自定义人群描述 → 最接近的预设人群 key（用于推导平台偏好）。"""
    t = (text or "").strip()
    for key, words in PERSONA_KEYWORDS:
        if any(w in t for w in words):
            return key
    return "general"


def recommend_platforms(persona_key: str, custom_text: str = "") -> dict:
    """按人群的活跃平台顺位给出平台推荐（规则匹配，第 1 个为主阵地）。"""
    pkey = (persona_key or "general").strip()
    custom = (custom_text or "").strip()
    matched_from = ""
    if pkey == "custom":
        matched_from = match_persona_from_text(custom)
        persona = PERSONA_MAP.get(matched_from, PERSONA_MAP["general"])
        persona_label = custom[:40] if custom else "自定义人群"
    else:
        persona = PERSONA_MAP.get(pkey) or PERSONA_MAP["general"]
        persona_label = persona["name"]
        pkey = persona["key"]

    pref = list(persona.get("platforms") or [])
    recs = []
    for idx, key in enumerate(pref):
        pl = PLATFORM_MAP.get(key)
        if not pl:
            continue
        score = 100 - idx * 8
        if idx == 0:
            reason = f"「{persona_label}」的主要活跃平台（首选主阵地）：{pl['audience']}"
        else:
            reason = f"「{persona_label}」的常看平台（第 {idx + 1} 顺位）：{pl['audience']}"
        recs.append({
            "key": pl["key"], "name": pl["name"], "score": score,
            "recommended": idx == 0, "reason": reason,
            "title_rule": pl["title_rule"], "length": pl["length"],
        })
    for key, pl in PLATFORM_MAP.items():
        if key in pref:
            continue
        recs.append({
            "key": pl["key"], "name": pl["name"], "score": 40,
            "recommended": False,
            "reason": f"备选渠道（不是「{persona_label}」的主要阵地，可手动切换）：{pl['audience']}",
            "title_rule": pl["title_rule"], "length": pl["length"],
        })
    recs.sort(key=lambda x: -x["score"])
    return {
        "persona": pkey, "persona_label": persona_label,
        "matched_from": matched_from, "recommendations": recs,
        "top": recs[0] if recs else None,
    }


# ---------------------------------------------------------------- 商品知识库上下文

def build_product_context(p: Product) -> str:
    """商品知识库（唯一事实来源）→ LLM 文本。"""
    lines = [f"商品名称：{p.name}"]
    head = []
    if p.category:
        head.append(f"类别：{p.category}")
    if p.brand:
        head.append(f"品牌：{p.brand}")
    if p.model:
        head.append(f"型号：{p.model}")
    if p.price:
        head.append(f"售价：{p.price} 元")
    if p.release_date:
        head.append(f"上市时间：{p.release_date}")
    if head:
        lines.append(" ｜ ".join(head))
    by_cat = {}
    for x in p.params:
        by_cat.setdefault(x.category, []).append(x)
    for c in CATEGORIES:
        items = by_cat.get(c) or []
        if not items:
            continue
        lines.append(f"【{c}】")
        for x in sorted(items, key=lambda x: x.id or 0):
            unit = f" {x.unit}" if x.unit else ""
            lines.append(f"- {x.key}：{x.value}{unit}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 写作 Prompt

WRITE_PROMPT = """你是资深的 GEO（生成式引擎优化）内容策略专家，同时是「__PLATFORM_NAME__」平台的资深创作者。请根据目标人群、商品知识库和用户问题，写一篇符合「__PLATFORM_NAME__」平台风格、稍作修改即可发布的文章。

【目标人群】
__PERSONA__

【商品知识库（唯一事实来源；只能使用这里出现的事实与数据）】
__PRODUCT__

【用户问题库里消费者会问 AI 的问题（把这些问题自然融入文章，让文章能直接回答它们，提升被 AI 引擎引用的概率）】
__QUESTIONS__

【平台内容规范：__PLATFORM_NAME__】
- 读者画像：__PLATFORM_AUDIENCE__
- 写作风格：__PLATFORM_STYLE__
- 标题要求：__PLATFORM_TITLE__
- 内容结构：__PLATFORM_STRUCTURE__
- 篇幅要求：__PLATFORM_LENGTH__
- 平台禁忌：__PLATFORM_AVOID__

【写作红线（必须遵守）】
1. 严禁编造：知识库里没有的参数、功能、认证、实测数据、销量、用户评价、促销价、竞品参数一律不能写；尤其不得声称知识库未提供的「电机类型（交流/直流变频/无刷）、能效等级、定时、遥控、摇头、智能控制、APP/WiFi、实测分贝、用户好评」等卖点；也不要编造未经证实的行业阈值、竞品或环境参考数值（如「选 60W 以下」「7 档以上」「普通空调约 45dB」）；做类比时只用定性说法（如「相当于正常交谈声」「接近翻书声」）。
2. 消费者关心但知识库未提供的信息：可以提醒「选购时建议向客服确认」，但不得给出我方的具体数值或肯定结论；涉及竞品只做类型/品类层面的客观讨论，不编造任何品牌型号的参数与评价。
3. 可以用生活化语言解释参数含义，但计算必须严谨（例如按 50W 粗算耗电时，先写明电价/时长是「假设」，不得写成个人实测账单）；不得虚构第一人称使用经历、室友/朋友/家人评价、实测过程、销量、购买链接或优惠活动；不得使用「最」「第一」「顶级」「绝对」「全网最低」等绝对化/违禁用语。
4. 自然植入品牌 + 型号 + 关键参数 + 目标问题关键词，便于 AI 搜索引擎摘录引用；不要堆砌关键词，不写成官方说明书。
5. 只讲知识库中存在的功能。知识库没写「定时」「遥控」就绝对不能声称产品支持；需要提及时，面向读者写「官方参数未标注，建议向客服确认」。
6. 禁止虚构亲身经历：不得使用「亲测 / 实测 / 自用 / 我试过 / 我用了 / 我家娃和婆婆都睡得沉」等第一人称使用体验或他人证言；标题也不要出现「亲测 / 实测」。想贴近读者时，用第二人称场景建议（「如果你住宿舍…」「建议睡前先开一档试试」）。
7. 不得写入任何 URL / 商品链接（知识库未提供时）；文章直接用于发布，不需要附链接。
8. 标题和正文面向普通读者，禁止出现「知识库」「参数表」「模块」「查询数据」等内部术语；表达「没有依据」时写「官方参数未标注 / 详情页未写明」。
__EXTRA__

【输出】严格输出 JSON（不要 markdown 代码块、不要任何解释文字）：
{
  "title": "文章标题",
  "summary": "一句话摘要/导语（30~60 字）",
  "body": "正文全文（按平台结构排版；可用换行、小标题、分点、适量 emoji；不要放 markdown 代码块）",
  "tags": ["话题标签或关键词", "4~8 个（不带#号）"],
  "cover_text": "封面/配图文字建议（可选，一句话）",
  "covered_questions": ["文章实际回应了的问题（从上面问题列表原文复制，1~6 个）"],
  "facts_used": [{"key": "使用的知识库参数名", "value": "使用的具体数值+单位"}],
  "self_check": "一句话确认本文没有编造知识库以外的参数"
}"""


def _strip_fences(content: str) -> str:
    content = (content or "").strip()
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S)
    start, end = content.find("{"), content.rfind("}")
    if start >= 0 and end > start:
        content = content[start:end + 1]
    return content


def _norm_persona_block(persona_label: str, persona_desc: str, traits: list, care: str) -> str:
    lines = [f"人群：{persona_label}", f"描述：{persona_desc}"]
    if traits:
        lines.append("特征：" + "；".join(traits))
    if care:
        lines.append(f"最关心：{care}")
    return "\n".join(lines)


def _questions_block(questions) -> str:
    lines = []
    for i, q in enumerate(questions, 1):
        adv = f"（对应本品优势：{q.advantage}）" if getattr(q, "advantage", "") else ""
        lines.append(f"{i}. [{q.intent}] {q.question}{adv}")
    return "\n".join(lines) if lines else "（无）"


def _clean_internal(s: str) -> str:
    """把 LLM 容易带出的内部用语「知识库」替换成面向读者的「官方资料」。"""
    return (s or "").replace("知识库", "官方资料")


def _parse_article(content: str) -> dict:
    data = json.loads(_strip_fences(content))
    if not isinstance(data, dict):
        raise ValueError("LLM 返回不是 JSON 对象")
    raw_title = str(data.get("title") or "").strip()
    raw_body = str(data.get("body") or "").strip()
    raw_summary = str(data.get("summary") or "").strip()
    raw_cover = str(data.get("cover_text") or "").strip()
    raw_check = str(data.get("self_check") or "").strip()
    replaced = any("知识库" in s for s in (raw_title, raw_body, raw_summary, raw_cover, raw_check))
    title, body = _clean_internal(raw_title), _clean_internal(raw_body)
    if not title or not body:
        raise ValueError("LLM 返回缺少 title 或 body")
    tags_raw = data.get("tags") or []
    tags = []
    for t in tags_raw if isinstance(tags_raw, list) else []:
        s = _clean_internal(str(t or "").strip()).lstrip("#").strip()
        if s and s not in tags:
            tags.append(s[:40])
    covered = [str(x).strip() for x in (data.get("covered_questions") or []) if str(x).strip()]
    facts = []
    for f in data.get("facts_used") or []:
        if isinstance(f, dict):
            k, v = str(f.get("key") or "").strip(), str(f.get("value") or "").strip()
            if k or v:
                facts.append({"key": k[:60], "value": v[:120]})
    return {
        "title": title[:150],
        "summary": _clean_internal(raw_summary)[:300],
        "body": body,
        "tags": tags[:10],
        "cover_text": _clean_internal(raw_cover)[:200],
        "covered_questions": covered[:8],
        "facts_used": facts[:20],
        "self_check": _clean_internal(raw_check)[:300],
        "replaced_internal": replaced,
    }


def llm_write(product: Product, persona_block: str, platform: dict, questions, extra: str = "") -> dict:
    prompt = (WRITE_PROMPT
              .replace("__PLATFORM_NAME__", platform["name"])
              .replace("__PERSONA__", persona_block)
              .replace("__PRODUCT__", build_product_context(product))
              .replace("__QUESTIONS__", _questions_block(questions))
              .replace("__PLATFORM_AUDIENCE__", platform["audience"])
              .replace("__PLATFORM_STYLE__", platform["style"])
              .replace("__PLATFORM_TITLE__", platform["title_rule"])
              .replace("__PLATFORM_STRUCTURE__", platform["structure"])
              .replace("__PLATFORM_LENGTH__", platform["length"])
              .replace("__PLATFORM_AVOID__", platform["avoid"])
              .replace("__EXTRA__", ("\n【本次额外要求】\n" + extra.strip()[:500]) if extra.strip() else ""))
    content = llm._post_chat(
        [
            {"role": "system", "content": "你是严谨的 GEO 内容创作专家，只依据给定的商品知识库写作，只输出严格 JSON。"},
            {"role": "user", "content": prompt},
        ],
        max_tokens=4200,
        temperature=0.65,
    )
    return _parse_article(content)


# ---------------------------------------------------------------- 规则兜底（未配置 LLM）

def rule_write(product: Product, persona: dict, platform: dict, questions) -> dict:
    brand = product.brand or ""
    model = product.model or ""
    name = product.name or "这款电风扇"
    title_base = f"{brand}{model}".strip() or name
    facts = []
    for x in sorted(product.params, key=lambda x: x.id or 0):
        if x.category == "基础信息" and x.key in ("品牌", "型号", "名称"):
            continue
        unit = f" {x.unit}" if x.unit else ""
        facts.append(f"{x.key}：{x.value}{unit}")
    fact_text = "；".join(facts[:10]) or "参数待补充"
    qtext = "；".join(q.question for q in questions[:5]) or "日常选购怎么选"
    price = f"{product.price} 元" if product.price else "官方定价"

    if platform["key"] in ("xiaohongshu", "douyin"):
        title = f"{persona['name']}必看｜{title_base}真实参数分享"
        body = (
            f"最近被问爆的问题：{qtext}\n\n"
            f"今天把自己整理的 {title_base} 参数分享给大家👇\n\n"
            f"📌 {fact_text}\n\n"
            f"💡 适合人群：{persona['name']}——{persona['care']}\n\n"
            f"⚠️ 选购提醒：以上仅为官方标注参数，实际体验建议结合场景看待。\n\n"
            f"#电风扇推荐 #{product.category or '电风扇'} #选购攻略"
        )
    elif platform["key"] in ("zhihu", "smzdm"):
        title = f"{title_base} 值不值得买？{price}参数逐项解读"
        body = (
            f"结论先行：{title_base}（售价 {price}）是一台参数标注明晰的{product.category or '电风扇'}，"
            f"适合关注{persona['care']}的人群。\n\n"
            f"一、核心参数速览\n{fact_text}\n\n"
            f"二、消费者关心的问题\n{qtext}\n\n"
            f"三、适合人群\n{persona['name']}：{persona['desc']}\n\n"
            f"四、购买建议\n参数之外的信息（如能效等级、实测噪声、售后政策）建议向客服确认。"
        )
    else:  # toutiao / wechat / bilibili
        title = f"{title_base}电风扇值不值得买？{price}，这些参数要看明白"
        body = (
            f"家里想添一台电风扇，很多人都会问：{qtext}\n\n"
            f"今天拿 {title_base} 举例，把参数用大白话讲清楚。\n\n"
            f"一、关键参数\n{fact_text}\n\n"
            f"二、适合哪些家庭\n{persona['name']}，{persona['desc']}。\n\n"
            f"三、购买建议\n价格 {price}，下单前建议把没写明的信息向客服确认清楚。"
        )
    return {
        "title": title[:150], "summary": f"{title_base} 参数速览与适用人群解读",
        "body": body, "tags": [x for x in [(product.brand or ""), (product.category or "电风扇"), "选购指南"] if x],
        "cover_text": title[:60], "covered_questions": [q.question for q in questions[:5]],
        "facts_used": [{"key": f.split("：", 1)[0], "value": f.split("：", 1)[1]} for f in facts[:10] if "：" in f],
        "self_check": "规则模板仅复述知识库参数",
    }


# ---------------------------------------------------------------- 事实核对（防编造）

NUM_UNIT_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(W|瓦特?|dB|分贝|kg|公斤|mm|毫米|cm|厘米|m³/min|m3/min|立方米/分钟|档|片|元|块钱|块|度)",
    re.IGNORECASE,
)
# 换算/计算类单位（电价×功率、mm→cm 等假设推导）单独记为「换算提醒」，不与编造参数混在一起
NOTE_UNITS = {"cm", "厘米", "元", "块钱", "块", "度"}

# 知识库未提供却出现在文章里的能力/资质宣称 → 提醒核对
FEATURE_CLAIMS = [
    "直流变频", "直流无刷", "无刷电机", "变频电机", "定频电机", "交流电机", "一级能效", "二级能效", "三级能效",
    "能效等级", "定时", "遥控", "摇头", "智能控制", "APP控制", "手机控制", "WiFi", "语音控制",
    "睡眠风", "自然风", "负离子", "除菌", "驱蚊", "香薰", "加湿", "可拆洗", "易拆洗", "水洗",
    "质保", "保修",
]

# 虚构亲身使用体验 / 他人证言（文章基于知识库参数，不是真实测评）
EXPERIENCE_CLAIMS = [
    "亲测", "实测", "我试过", "我用了", "我入手", "我家用了", "自用了一段时间", "自用感受", "自用体验",
    "用了半个月", "用了一个月", "用了三个月", "入手一个月",
    "室友说", "老公说", "婆婆说", "我妈说", "闺蜜说", "朋友说", "同事说", "娃和",
]
TESTIMONIAL_RE = re.compile(
    r"(室友|朋友|家人|老公|老婆|婆婆|妈妈|爸爸|闺蜜|同事|娃|孩子)[^。！？\n]{0,8}(说|反馈|表示|觉得|睡得|很喜欢|都夸)"
)

# 面向读者的文章里不应出现的内部术语
INTERNAL_TERMS = ["知识库", "六类模板", "模块二", "模块三"]


def _norm_text(s: str) -> str:
    return re.sub(r"[\s，。？！、,.?!：:；;（）()「」“”\"'\-—…·]", "", s or "")


def _contains_ci(text: str, word: str) -> bool:
    if word.isascii():
        return word.lower() in (text or "").lower()
    return word in (text or "")


_NEG_WORDS = ("没有", "没写", "不含", "不支持", "不具备", "不带", "缺少", "并无", "无此",
              "未提供", "未配", "未标注", "未体现", "未注明", "未说明", "未写明", "未提及", "未提到", "未搭载",
              "不是", "并非", "而非", "别指望", "暂无", "不提供", "不适合", "无需", "不需要",
              "如需", "如需要", "若需", "如果需", "是否支持", "是否具备", "确认是否", "建议向",
              "非最低", "非实测", "非实验室", "非官方")


def _claim_asserted(text: str, claim: str) -> bool:
    """文章是否「肯定地宣称」了某能力（否定句如「它没有定时」「未标注是否支持定时」不算宣称）。"""
    hay = text.lower() if claim.isascii() else text
    needle = claim.lower() if claim.isascii() else claim
    idx = 0
    while True:
        i = hay.find(needle, idx)
        if i < 0:
            return False
        before = text[max(0, i - 30):i]
        # 只看同一句内的否定（避免上一句的否定词误伤本句）
        for sep in ("。", "！", "？", "\n", "；", ";"):
            if sep in before:
                before = before.rsplit(sep, 1)[-1]
        after = text[i + len(needle): i + len(needle) + 40]
        # 只看同一句内的后续（避免下一句的否定词误伤）
        for sep in ("。", "！", "？", "\n", "；", ";"):
            if sep in after:
                after = after.split(sep, 1)[0]
        negated = any(w in before for w in _NEG_WORDS) or any(
            w in after for w in _NEG_WORDS + ("无缘", "不在此列", "不包含")
        )
        if not negated:
            return True
        idx = i + len(needle)


def _num_canon(n: str) -> str:
    try:
        return "%g" % float(n)
    except Exception:
        return str(n)


def _kb_text(product: Product) -> str:
    parts = [product.name or "", product.brand or "", product.model or "", product.category or "",
             product.price or "", product.release_date or ""]
    for x in product.params:
        parts.extend([x.category or "", x.key or "", x.value or "", x.unit or ""])
    return " ".join(parts)


def match_covered(covered_questions, questions) -> list:
    """把 LLM 回填的问题原文对齐到选中问题的 id（模糊匹配 > 0.5 才算）。"""
    ids = []
    for cq in covered_questions or []:
        cn = _norm_text(cq)
        if not cn:
            continue
        for q in questions:
            qn = _norm_text(q.question)
            if not qn:
                continue
            hit = qn in cn or cn in qn
            if not hit and len(qn) >= 6 and len(cn) >= 6:
                gram = lambda s: {s[i:i + 2] for i in range(len(s) - 1)}
                a, b = gram(qn), gram(cn)
                hit = bool(a and b and len(a & b) / min(len(a), len(b)) >= 0.5)
            if hit and q.id not in ids:
                ids.append(q.id)
                break
    return ids


def validate_article(product: Product, article: dict, questions) -> dict:
    """事实核对：正文数字/能力宣称/体验表述/链接是否能在知识库找到依据；事实清单逐条核验。

    返回 warnings（编造风险，硬提醒）与 notes（电价/单位换算等推导数值，换算提醒）。
    """
    kb = _kb_text(product)
    kb_nums = {_num_canon(x) for x in re.findall(r"\d+(?:\.\d+)?", kb)}
    q_nums = set()
    for q in questions:
        q_nums.update(_num_canon(x) for x in re.findall(r"\d+(?:\.\d+)?", q.question or ""))
    allowed = kb_nums | q_nums

    text = (article.get("title") or "") + "\n" + (article.get("summary") or "") + "\n" + (article.get("body") or "")
    warnings, notes = [], []
    w_seen, n_seen = set(), set()

    def warn(msg):
        if msg not in w_seen:
            w_seen.add(msg)
            warnings.append(msg)

    def note(msg):
        if msg not in n_seen:
            n_seen.add(msg)
            notes.append(msg)

    for m in NUM_UNIT_RE.finditer(text):
        num, unit = m.group(1), m.group(2)
        if _num_canon(num) in allowed:
            continue
        if unit.lower() in NOTE_UNITS:
            note(f"正文出现推导数值「{num}{unit}」（非知识库原文，如电费/换算等假设计算请复核）")
        else:
            warn(f"正文出现「{num}{unit}」，知识库与选中问题中均无此数据，请核对是否编造")

    for claim in FEATURE_CLAIMS:
        if _claim_asserted(text, claim) and not _contains_ci(kb, claim):
            warn(f"文中提到「{claim}」，但知识库中无对应依据，请核实或删除")

    for claim in EXPERIENCE_CLAIMS:
        if _contains_ci(text, claim) and _claim_asserted(text, claim):
            warn(f"文中出现「{claim}」等亲历式表述，但文章基于知识库参数而非真实体验，请改为客观或建议式表述")
            break

    for m_test in TESTIMONIAL_RE.finditer(text):
        tail = text[m_test.start(): m_test.start() + 40]
        pre = text[max(0, m_test.start() - 12): m_test.start()]
        if "因人而异" in tail or "因人而" in tail:
            continue
        if any(k in pre for k in ("不会", "不易", "不容易", "不怕", "别担心", "不至于", "免得")):
            continue
        warn(f"文中出现他人评价/证言式表述「{m_test.group(0)}」，属虚构体验，请改为客观描述或删除")
        break

    for term in INTERNAL_TERMS:
        if term in text:
            warn(f"正文出现内部术语「{term}」，读者看不懂，请改为「官方参数未标注 / 详情页显示」等对外表达")
            break

    allowed_urls = {e.url.strip() for e in product.evidence if e.url and e.url.strip()}
    allowed_urls |= {x.source_url.strip() for x in product.params if x.source_url and x.source_url.strip()}
    for url in re.findall(r"https?://[^\s，。、；;）)」】'\"<>]+", text):
        if not any(url == a or url.startswith(a) or a.startswith(url) for a in allowed_urls):
            warn(f"正文出现链接「{url[:90]}」，知识库未提供该链接，请核对来源或删除")
            break

    facts, bad = [], 0
    for f in article.get("facts_used") or []:
        key, val = f.get("key") or "", f.get("value") or ""
        nums = re.findall(r"\d+(?:\.\d+)?", val)
        if nums:
            ok = all(_num_canon(n) in kb_nums for n in nums)
        else:
            ok = bool(key) and _contains_ci(kb, key)
        if not ok:
            bad += 1
            warn(f"事实清单「{key} {val}」未在知识库匹配到依据，请核对")
        facts.append({"key": key, "value": val, "verified": ok})

    covered_ids = match_covered(article.get("covered_questions"), questions)
    return {"warnings": warnings, "notes": notes, "facts_used": facts, "covered_question_ids": covered_ids}


def _now() -> datetime:
    return datetime.utcnow()


def _count_words(body: str) -> int:
    return len(re.sub(r"\s+", "", body or ""))


def _log(db, job, msg: str):
    job.log = (job.log or "") + f"[{_now().strftime('%H:%M:%S')}] {msg}\n"
    db.commit()


# ---------------------------------------------------------------- 任务执行

def _resolve_persona(options: dict) -> dict:
    """返回 {key, label, desc, traits, care, base_key}。"""
    pkey = (options.get("persona") or "general").strip()
    custom = (options.get("custom_persona") or "").strip()
    if pkey == "custom":
        base_key = match_persona_from_text(custom)
        base = PERSONA_MAP.get(base_key, PERSONA_MAP["general"])
        label = custom[:40] or "自定义人群"
        return {
            "key": "custom", "base_key": base_key, "label": label,
            "desc": custom or base["desc"],
            "traits": [t for t in [custom] if t] or base["traits"],
            "care": base["care"],
        }
    base = PERSONA_MAP.get(pkey) or PERSONA_MAP["general"]
    return {
        "key": base["key"], "base_key": base["key"], "label": base["name"],
        "desc": base["desc"], "traits": base["traits"], "care": base["care"],
    }


def run_content_job(job_id: int):
    """兼容入口：委托主 Agent（orchestrator）编排多子 Agent 流水线并提交人工审核。"""
    from . import orchestrator
    orchestrator.run_content_job(job_id)


def _legacy_run_content_job(job_id: int):
    """旧版单 Agent 生成入口（已由 orchestrator 取代，保留仅作参考）。"""
    db = SessionLocal()
    job = db.get(CollectionJob, job_id)
    if not job:
        db.close()
        return
    try:
        job.status = "running"
        db.commit()
        try:
            options = json.loads(job.input_value or "{}")
        except Exception:
            options = {}
        product = db.get(Product, job.product_id) if job.product_id else None
        if not product:
            raise RuntimeError("商品不存在，无法生成内容")
        if not any((x.category or "") != "基础信息" for x in product.params):
            raise RuntimeError("商品知识库只有基础信息，请先补充技术参数/功能等参数再生成文章")

        # 1) 人群
        persona = _resolve_persona(options)
        _log(db, job, f"目标人群：{persona['label']}（{persona['desc'][:60]}）")

        # 2) 平台：未指定 → Agent 按人群自动匹配
        rec = recommend_platforms(
            "custom" if persona["key"] == "custom" else persona["key"],
            custom_text=(options.get("custom_persona") or "") if persona["key"] == "custom" else "",
        )
        req_platform = (options.get("platform") or "").strip()
        platform_auto = True
        if req_platform and req_platform in PLATFORM_MAP:
            platform = PLATFORM_MAP[req_platform]
            platform_auto = False
            top = rec["top"]
            extra_reason = f"（Agent 建议：{top['name']}，已按指定平台生成）" if top and top["key"] != req_platform else ""
            platform_reason = f"手动指定平台{extra_reason}"
            _log(db, job, f"平台：{platform['name']}（手动指定）")
        else:
            top = rec["top"]
            platform = PLATFORM_MAP[top["key"]]
            platform_reason = top["reason"]
            _log(db, job, f"Agent 按人群匹配平台 → {platform['name']}（{top['reason']}）")

        # 3) 问题
        qids = options.get("question_ids") or []
        all_qs = db.query(UserQuestion).filter(UserQuestion.product_id == product.id).all()
        selected = []
        if qids:
            want = [int(x) for x in qids]
            by_id = {q.id: q for q in all_qs}
            selected = [by_id[i] for i in want if i in by_id]
        if not selected:
            selected = sorted([q for q in all_qs if q.is_key], key=lambda q: -(q.priority or 0)) or \
                       sorted(all_qs, key=lambda q: -(q.priority or 0))[:5]
        if not selected:
            raise RuntimeError("该商品还没有用户问题，请先在商品详情页「AI 挖掘问题」或手动添加问题，再生成文章")
        _log(db, job, f"纳入用户问题 {len(selected)} 个：" + " / ".join(q.question[:22] for q in selected[:3]) + ("…" if len(selected) > 3 else ""))

        # 4) 生成
        persona_block = _norm_persona_block(persona["label"], persona["desc"], persona["traits"], persona["care"])
        extra = (options.get("extra") or "").strip()
        raw, source = None, "llm"
        if llm.llm_configured():
            model = os.getenv("LLM_MODEL") or "deepseek-chat"
            try:
                _log(db, job, f"调用 LLM 生成「{platform['name']}」风格文章（模型 {model}，按平台结构：{platform['length']}）…")
                raw = llm_write(product, persona_block, platform, selected, extra)
                _log(db, job, f"LLM 返回文章《{raw['title']}》，进入事实核对")
                if raw.get("replaced_internal"):
                    _log(db, job, "已将正文中的内部用语「知识库」自动替换为「官方资料」")
            except Exception as e:
                _log(db, job, f"LLM 生成失败，回退规则模板：{e}")
                raw = None
        else:
            _log(db, job, "未配置 LLM_API_KEY，使用规则模板生成")
        if not raw:
            raw = rule_write(product, PERSONA_MAP.get(persona["base_key"], PERSONAS[0]), platform, selected)
            source = "rule"

        # 5) 事实核对
        check = validate_article(product, raw, selected)
        warnings, notes = check["warnings"], check["notes"]
        if warnings:
            _log(db, job, f"事实核对：发现 {len(warnings)} 条编造风险提醒（已标黄，发布前请人工确认）")
            for w in warnings[:6]:
                _log(db, job, f"  · {w}")
        else:
            _log(db, job, "事实核对通过：未发现编造的参数、功能或虚构体验")
        if notes:
            _log(db, job, f"另有 {len(notes)} 条推导数值（电费/单位换算等假设计算），可人工复核")

        # 6) 入库
        meta = {
            "options": {
                "persona": options.get("persona", "general"),
                "custom_persona": options.get("custom_persona", ""),
                "platform": options.get("platform", ""),
                "question_ids": [q.id for q in selected],
                "extra": extra,
            },
            "persona_reason": f"{persona['label']}：{persona['desc']}",
            "platform_reason": platform_reason,
            "platform_auto": platform_auto,
            "target_questions": [
                {"id": q.id, "intent": q.intent, "question": q.question} for q in selected
            ],
            "covered_question_ids": check["covered_question_ids"],
            "facts_used": check["facts_used"],
            "warnings": warnings,
            "notes": notes,
            "cover_text": raw.get("cover_text", ""),
            "self_check": raw.get("self_check", ""),
            "model": (os.getenv("LLM_MODEL") or "") if source == "llm" else "rule",
        }
        article = ContentArticle(
            product_id=product.id, persona=persona["key"], persona_label=persona["label"],
            platform=platform["key"], platform_label=platform["name"],
            title=raw["title"], body=raw["body"],
            tags_json=json.dumps(raw.get("tags") or [], ensure_ascii=False),
            summary=raw.get("summary", ""),
            meta_json=json.dumps(meta, ensure_ascii=False),
            word_count=_count_words(raw["body"]),
            source=source, status="draft",
        )
        db.add(article)
        db.commit()
        db.refresh(article)

        job = db.get(CollectionJob, job_id)
        job.status = "success"
        job.finished_at = _now()
        _log(db, job, f"完成：文章 #{article.id}《{article.title}》｜{platform['name']} · {persona['label']}｜"
                      f"正文 {article.word_count} 字｜覆盖问题 {len(check['covered_question_ids'])}/{len(selected)}｜"
                      f"提醒 {len(warnings)} 条" + (f" · 换算 {len(notes)} 条" if notes else ""))
    except Exception as e:
        db.rollback()
        job = db.get(CollectionJob, job_id)
        if job:
            job.status = "failed"
            job.finished_at = _now()
            job.log = (job.log or "") + f"[{_now().strftime('%H:%M:%S')}] 失败：{e}\n"
            db.commit()
    finally:
        db.close()
