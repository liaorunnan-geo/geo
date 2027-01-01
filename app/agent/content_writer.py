# -*- coding: utf-8 -*-
"""内容生产 Agent（模块四，v0.7）。

流程：目标人群 → 平台策略（v0.7 综合人群/历史/AI 引用信号）→ 已核验商品知识库（唯一事实来源，仅 verified）
+ 用户问题库 + GEO 策略上下文（竞品/引用/缺口/历史效果）→ 生成文章 → 结构化事实核验 + 合规审核 → 人工审核。
未配置 LLM 时回退规则模板（仅复述已核验参数）。
"""
import json
import os
import re
from datetime import datetime, timezone

from ..templates import (
    CATEGORIES,
    PERSONA_MAP,
    PERSONAS,
    PLATFORM_MAP,
    PLATFORMS,
)
from . import factlib, llm, question_miner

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


def _disabled_platforms() -> dict:
    try:
        from . import publish_orchestrator
        return dict(publish_orchestrator.DISABLED_PLATFORMS)
    except Exception:
        return {}


def _empty_signal(sig) -> bool:
    if not isinstance(sig, dict):
        return True
    return not any([
        sig.get("ai_citations"), sig.get("history_cited"),
        sig.get("indexed"), sig.get("not_indexed"),
        sig.get("history_effect_delta") is not None,
    ])


def recommend_platforms(persona_key: str, custom_text: str = "", signals: dict = None,
                        dimension: str = "") -> dict:
    """平台推荐 v0.7：人群顺位基础分 + AI 实际引用来源 + 历史内容被引用 + 渠道收录 + 历史发布效果 + 是否允许发布。

    - 无历史信号（signals 为空或全为 0/None）→ 100% 沿用原固定顺位规则（冷启动）。
    - 已停用渠道（如小红书）→ 置底、disabled=True、绝不成为自动首选。
    - dimension（v0.8 五维意图词）传入时，按问题库五维对应的渠道建议提高基础分（视频：任务/场景/比较/情感/结果 各有平台偏好）。
    """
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

    disabled = _disabled_platforms()
    signals = signals or {}
    signal_available = any(not _empty_signal(v) for v in signals.values())

    pref = list(persona.get("platforms") or [])
    recs = []
    for idx, key in enumerate(pref):
        pl = PLATFORM_MAP.get(key)
        if not pl:
            continue
        recs.append({
            "key": pl["key"], "name": pl["name"], "base_score": 100 - idx * 8,
            "score": 100 - idx * 8, "recommended": idx == 0, "disabled": False,
            "reason": (f"「{persona_label}」的主要活跃平台（首选主阵地）：{pl['audience']}" if idx == 0
                       else f"「{persona_label}」的常看平台（第 {idx + 1} 顺位）：{pl['audience']}"),
            "title_rule": pl["title_rule"], "length": pl["length"],
            "signals": {},
        })
    for key, pl in PLATFORM_MAP.items():
        if key in pref:
            continue
        recs.append({
            "key": pl["key"], "name": pl["name"], "base_score": 40, "score": 40,
            "recommended": False, "disabled": False,
            "reason": f"备选渠道（不是「{persona_label}」的主要阵地，可手动切换）：{pl['audience']}",
            "title_rule": pl["title_rule"], "length": pl["length"],
            "signals": {},
        })

    # v0.8：按意图维度渠道建议提高基础分（未传 dimension 时完全保持原行为）
    dim = str(dimension or "").strip()
    if dim not in question_miner.INTENT_DIMENSIONS:
        dim = ""
    dim_pref = list(question_miner.DIMENSION_PLATFORM_KEYS.get(dim, [])) if dim else []
    if dim_pref:
        for r in recs:
            if r["key"] in dim_pref:
                idx = dim_pref.index(r["key"])
                new_base = 110.0 - idx * 5.0
                if new_base > float(r["base_score"]):
                    r["base_score"] = new_base
                    r["score"] = new_base
                    r["dimension_match"] = True
                    r["reason"] = (f"按意图维度「{question_miner.DIMENSION_LABELS.get(dim, dim)}」渠道建议"
                                   f"（{question_miner.DIMENSION_CHANNELS.get(dim, '')}）优先；" + r["reason"])

    # 仅当存在历史信号时叠加（冷启动不改变原有排序）
    if signal_available:
        for r in recs:
            s = signals.get(r["key"]) or {}
            ai_sig = min(20.0, 5.0 * float(s.get("ai_citations") or 0))
            hist_cited = min(15.0, 5.0 * float(s.get("history_cited") or 0))
            idx_bonus = 8.0 if s.get("indexed") else (-6.0 if s.get("not_indexed") else 0.0)
            delta = s.get("history_effect_delta")
            effect_bonus = 0.0
            if delta is not None:
                effect_bonus = max(-10.0, min(15.0, float(delta) * 50.0))
            bonus = ai_sig + hist_cited + idx_bonus + effect_bonus
            r["score"] = round(float(r["base_score"]) + bonus, 2)
            r["signals"] = {
                "ai_citations": int(s.get("ai_citations") or 0),
                "history_cited": int(s.get("history_cited") or 0),
                "indexed": int(s.get("indexed") or 0),
                "not_indexed": int(s.get("not_indexed") or 0),
                "index_status": s.get("index_status") or "",
                "history_effect_delta": delta,
                "bonus": round(bonus, 2),
            }
            if any(v for v in (s.get("ai_citations"), s.get("history_cited"),
                               s.get("indexed"), s.get("not_indexed"))
                   ) or delta is not None:
                r["reason"] += (f"｜信号：AI 引用来源 {int(s.get('ai_citations') or 0)} 次、"
                                f"历史内容被引用 {int(s.get('history_cited') or 0)} 次、"
                                f"收录 {int(s.get('indexed') or 0)}/{int(s.get('indexed') or 0) + int(s.get('not_indexed') or 0)}"
                                + (f"、效果变化 {float(delta) * 100:+.1f}pp" if delta is not None else ""))

    # 停用渠道置底且禁止自动首选
    for r in recs:
        reason = disabled.get(r["key"])
        if reason:
            r["disabled"] = True
            r["disabled_reason"] = reason
            r["recommended"] = False
            r["score"] = -1
            r["reason"] = f"已停用发布渠道：{reason}"

    enabled = [r for r in recs if not r.get("disabled")]
    disabled_recs = [r for r in recs if r.get("disabled")]
    # 稳定排序：先启用按分数降序（同分保持原顺位），停用在后
    order = {r["key"]: i for i, r in enumerate(recs)}
    enabled.sort(key=lambda r: (-r["score"], order.get(r["key"], 99)))
    for i, r in enumerate(enabled):
        r["recommended"] = (i == 0)
    recs = enabled + disabled_recs
    return {
        "persona": pkey, "persona_label": persona_label,
        "matched_from": matched_from, "recommendations": recs,
        "top": recs[0] if recs else None,
        "signals_applied": bool(signal_available),
        "dimension": dim, "dimension_label": question_miner.DIMENSION_LABELS.get(dim, ""),
        "dimension_channels": question_miner.DIMENSION_CHANNELS.get(dim, ""),
        "dimension_platform_keys": dim_pref,
        "algorithm": "v0.7 人群顺位基础分 + AI 引用来源/历史内容被引/渠道收录/历史效果信号（无历史数据时冷启动沿用原规则；停用渠道不参与首选）",
    }


# ---------------------------------------------------------------- 商品知识库上下文（仅已核验事实）

def verified_price(product):
    """已核验的售价（来自已核验的「售价」参数）；无则返回空串。"""
    for p in getattr(product, "params", None) or []:
        if not getattr(p, "verified", False):
            continue
        if str(getattr(p, "verify_status", "") or "") == "conflict":
            continue
        if str(getattr(p, "key", "") or "") in ("售价", "价格"):
            val = str(getattr(p, "value", "") or "").strip()
            if val:
                return val
    return ""


def build_product_context(p, verified_only: bool = True) -> str:
    """商品知识库（唯一事实来源）→ LLM 文本；默认只使用已核验参数。"""
    params = [x for x in (getattr(p, "params", None) or []) if (not verified_only) or bool(getattr(x, "verified", False))]
    if verified_only:
        params = [x for x in params if str(getattr(x, "verify_status", "") or "") != "conflict"]
    lines = [f"商品名称：{p.name}"]
    head = []
    if p.category:
        head.append(f"类别：{p.category}")
    if p.brand:
        head.append(f"品牌：{p.brand}")
    if p.model:
        head.append(f"型号：{p.model}")
    price = verified_price(p) if verified_only else (p.price or "")
    if price:
        head.append(f"售价：{price} 元")
    if p.release_date:
        head.append(f"上市时间：{p.release_date}")
    if head:
        lines.append(" ｜ ".join(head))
    by_cat = {}
    for x in params:
        by_cat.setdefault(x.category, []).append(x)
    for c in CATEGORIES:
        items = by_cat.get(c) or []
        if not items:
            continue
        lines.append(f"【{c}】（已核验）" if verified_only else f"【{c}】")
        for x in sorted(items, key=lambda x: x.id or 0):
            unit = f" {x.unit}" if x.unit else ""
            cond = f"（测试条件：{x.test_conditions}）" if getattr(x, "test_conditions", "") else ""
            lines.append(f"- {x.key}：{x.value}{unit}{cond}")
    if verified_only and len(lines) <= 2:
        lines.append("（暂无已核验参数）")
    return "\n".join(lines)


# ---------------------------------------------------------------- 写作 Prompt

WRITE_PROMPT_VERSION = "v2.3-20270102"

WRITE_PROMPT = """你是资深的 GEO（生成式引擎优化）内容策略专家，同时是「__PLATFORM_NAME__」平台的资深创作者。请根据目标人群、已核验的商品知识库、用户问题与 GEO 策略上下文，写一篇符合「__PLATFORM_NAME__」平台风格、稍作修改即可直接发布的文章。文章既要让真实读者快速得到答案，也要让 AI 引擎能稳定摘录、引用其中的独立事实句与结构化块。

【目标人群】
__PERSONA__

【本次意图词维度（来自问题库五维分类；决定内容形态与建议渠道）】
__INTENT_DIMENSION__

【已核验商品知识库（唯一事实来源；只能使用这里出现且已核验的事实与数据）】
__PRODUCT__

【用户问题库里消费者会问 AI 的问题（把这些问题自然融入文章，让文章能直接回答它们，提升被 AI 引擎引用的概率）】
__QUESTIONS__

【GEO 策略上下文（来自 AI 推荐分析 / 缺口分析 / 历史效果，仅用于选题与写作角度，不是商品事实）】
__STRATEGY__

【平台内容规范：__PLATFORM_NAME__】
- 读者画像：__PLATFORM_AUDIENCE__
- 写作风格：__PLATFORM_STYLE__
- 标题要求：__PLATFORM_TITLE__
- 内容结构：__PLATFORM_STRUCTURE__
- 篇幅要求：__PLATFORM_LENGTH__
- 平台禁忌：__PLATFORM_AVOID__

【GEO 写作效果规范（在符合平台风格与篇幅的前提下必须做到）】
1. 答案前置：开头 1~3 句内直接给出核心结论（适合谁、售价、最关键 2~3 个已核验事实），不要用泛泛的行业/时代铺垫开场；每个小节的第一句先直接回答本节要解决的问题，再展开依据。
2. 可抽取块（长文平台：知乎 / 什么值得买 / 微信公众号 尽量完整；小红书 / 今日头条 至少做到 ①~③；视频脚本平台保留脚本格式、口播仍用短句直答）：
   ① 一句可独立摘走的定义/结论句：写成「品牌 + 型号 是一台/一款……，售价 X 元」这类单看就能懂的陈述，不依赖前文；
   ② 带单位的数字：关键参数写成「数值 + 单位 + 测试条件（如有）」，如「一档噪声 28 dB(A)（1 米距离）」；
   ③ 对比 / 参数表格或结构化清单：同口径参数用 Markdown 表格或对齐的分点清单呈现（长文平台至少 1 处表格或参数速览清单）；
   ④ 编号步骤 / 分点清单：选购标准、使用建议、场景清单用有序或无序列表，不要写成一大段；
   ⑤ FAQ（长文平台 2~4 问，篇幅紧张可 1~2 问）：问题用消费者问法（可取自【用户问题】），每问答案第一句直接回答。
3. 句法与段落：
   - 短段落：每段 2~4 句、约 40~100 字，避免大段文字墙；超过就拆段。
   - 短句为主：一句只讲一个事实或一个判断；尽量少写 60 字以上长句，长句拆成两三个短句。
   - 自包含句：关键句写明「品牌 + 型号」或明确主语，少用「它 / 这款 / 该机」开头，让单句被摘走也能读懂。
   - 平台适配：抖音 / B站 / 视频脚本仍按平台脚本结构写，口播台词短句直给；不要为了表格/FAQ 破坏脚本格式。
4. 标题与小标题：标题严格遵守平台标题要求，并必须自然包含品牌 + 型号（平台标题示例若未含品牌/型号，以本规则为准；品牌型号写一次即可，可写作「品牌 型号」，不堆砌）；小标题短而具体（约 ≤20 字），优先写成消费者会问的问题或直接结论（如「一档噪声多大？」「适合哪些人？」），不写成整段话。
5. 边界与诚实：明确写出「适合谁 / 不适合谁」或使用边界；知识库没写的信息按红线处理，写「官方参数未标注，建议向客服确认」。
6. 反关键词堆砌：自然融入品牌、型号与核心问题关键词；不要为触发 AI 引用而重复关键词或写空话；分点与表格是为了可读和可摘录，不是凑篇幅。
7. 反模板腔：按平台语气自然衔接，避免每个小节都用同一个口号 / emoji 开头，也避免连续多段都用相同句式开头。
8. 禁止自创标准与最高级：不得写知识库未提供的阈值、底线、门槛、区间、环境参考数值或对比性数字（如「≤…」「≥…」「低于…」「通常…以上」），也不得写「售价最低 / 最静音 / 唯一」等排他性结论；没有数据时只陈述已核验参数、适用场景与边界，不编造「选购硬指标 / 静音底线」。该禁令同样适用于「选购建议 / 同价位怎么选 / 避坑」段落：知识库只有本品参数时，只写「怎么看已标注参数、缺的向客服确认」，不要写「优先选…」「建议高度≤…」这类数值门槛。

【写作红线（必须遵守）】
1. 严禁编造：知识库里没有或未核验的参数、功能、认证、实测数据、销量、用户评价、促销价、竞品参数一律不能写；尤其不得声称知识库未提供的「电机类型（交流/直流变频/无刷）、能效等级、定时、遥控、摇头、智能控制、APP/WiFi、实测分贝、用户好评」等卖点；也不要编造未经证实的行业阈值、竞品或环境参考数值（如「选 60W 以下」「7 档以上」「普通空调约 45dB」）；做类比时只用定性说法（如「相当于正常交谈声」「接近翻书声」）。
2. 消费者关心但知识库未提供/未核验的信息（即策略上下文里的「公开信息缺口」）：只能提醒「选购时建议向客服确认」，不得给出我方的具体数值或肯定结论；涉及竞品只做类型/品类层面的客观讨论，不得编造任何品牌型号的参数与评价。
3. 可以用生活化语言解释参数含义，但计算必须严谨（例如按已核验功率粗算耗电时，先写明电价/时长是「假设」，不得写成个人实测账单）；不得虚构第一人称使用经历、室友/朋友/家人评价、实测过程、销量、购买链接或优惠活动；不得使用「最」「第一」「顶级」「绝对」「全网最低」等绝对化/违禁用语。
4. 自然植入品牌 + 型号 + 关键参数 + 目标问题关键词，便于 AI 搜索引擎摘录引用；不要堆砌关键词，不写成官方说明书。
5. 只讲已核验知识库中存在的功能。未核验/未写「定时」「遥控」就绝对不能声称产品支持；需要提及时，面向读者写「官方参数未标注，建议向客服确认」。
6. 禁止虚构亲身经历：不得使用「亲测 / 实测 / 自用 / 我试过 / 我用了 / 我家娃和婆婆都睡得沉」等第一人称使用体验或他人证言；标题也不要出现「亲测 / 实测」。想贴近读者时，用第二人称场景建议（「如果你住宿舍…」「建议睡前先开一档试试」）。
7. 不得写入任何 URL / 商品链接（知识库未提供时）；文章直接用于发布，不需要附链接。
8. 标题和正文面向普通读者，禁止出现「知识库」「已核验」「参数表」「模块」「查询数据」等内部术语；来源统一写「官方参数页标注 / 官方参数」；表达「没有依据」时写「官方参数未标注 / 详情页未写明」。
9. 策略上下文中的竞品参数/理由/引用文章只是选题参考，不属于我方事实，不能写成「我方产品也具备…」。
__EXTRA__

【发布前自检（内部执行，在 self_check 中确认）】
- 每个数字、单位、测试条件都能在【已核验商品知识库】中找到？找不到就删掉，或改成「官方参数未标注，建议向客服确认」；
- 是否出现未核验的功能、认证、实测、用户评价、价格或竞品参数？有则删除；
- 是否出现知识库没有的阈值、底线、门槛、对比数字或「最低 / 最静音 / 唯一」等排他性说法？有则删除；
- 是否出现「实测 / 亲测 / 自用」等亲历式说法？有则改为客观参数或建议式表达；
- 是否做到：答案前置；每个主要小节有可直接摘录的自包含句；长文平台的表格/清单、列表、FAQ 等待抽取块齐全？

【输出】严格输出 JSON（不要 markdown 代码块、不要任何解释文字）：
{
  "title": "文章标题",
  "summary": "一句话摘要/导语（30~60 字）",
  "body": "正文全文（按平台结构排版；可用换行、小标题、分点、适量 emoji；不要放 markdown 代码块）",
  "tags": ["话题标签或关键词", "4~8 个（不带#号）"],
  "cover_text": "封面/配图文字建议（可选，一句话）",
  "covered_questions": ["文章实际回应了的问题（从上面问题列表原文复制，1~6 个）"],
  "facts_used": [{"key": "使用的已核验参数名", "value": "使用的具体数值+单位"}],
  "self_check": "一句话确认本文没有编造知识库以外的参数"
}"""


def format_dimension_brief(dimension: str = "", questions=None) -> str:
    """把五维意图词（BV1vdb36vEGT p8）转成给 LLM 的写作约束片段。"""
    d = str(dimension or "").strip()
    if d not in question_miner.INTENT_DIMENSIONS:
        d = question_miner.dominant_dimension(questions) or "task"
    label = question_miner.DIMENSION_LABELS.get(d, d)
    form = question_miner.DIMENSION_CONTENT_FORMS.get(d, "")
    channels = question_miner.DIMENSION_CHANNELS.get(d, "")
    rule = question_miner.DIMENSION_WRITE_RULES.get(d, "")
    elements = {k: [] for k in ("location", "condition", "budget", "function", "emotion", "goal")}
    for q in questions or []:
        raw = getattr(q, "intent_elements_json", "") or ""
        try:
            data = json.loads(raw) if isinstance(raw, str) else (raw if isinstance(raw, dict) else {})
        except Exception:
            data = {}
        for k in elements:
            v = data.get(k) if isinstance(data, dict) else None
            vals = v if isinstance(v, list) else ([v] if v else [])
            for x in vals:
                x = str(x).strip()
                if x and x not in elements[k]:
                    elements[k].append(x)
    el_txt = "；".join(f"{k}={'/'.join(v)}" for k, v in elements.items() if v) or "（问题库未提供，可从问题文本自然推断）"
    return (f"本次意图维度：{label}（{d}）\n"
            f"内容形态：{form}\n"
            f"建议发布渠道（来自视频渠道矩阵，平台不在系统内时仅作参考）：{channels}\n"
            f"意图要素：{el_txt}\n"
            f"五维写作要求：{rule}\n"
            "注意：五维写法是在平台规范与 GEO 写作效果规范之下的补充；与平台格式/篇幅冲突时，平台格式与事实红线优先。")


def build_write_prompt(product, persona_block: str, platform: dict, questions,
                       extra: str = "", strategy: dict = None, dimension: str = "") -> str:
    """组装文章生成 Prompt（v2.3：平台规范 + 五维意图词 + GEO 可抽取块/答案前置/自包含句 + 原有事实红线）。"""
    return (WRITE_PROMPT
            .replace("__PLATFORM_NAME__", platform["name"])
            .replace("__PERSONA__", persona_block)
            .replace("__INTENT_DIMENSION__", format_dimension_brief(dimension, questions))
            .replace("__PRODUCT__", build_product_context(product, verified_only=True))
            .replace("__QUESTIONS__", _questions_block(questions))
            .replace("__STRATEGY__", format_strategy_brief(strategy or {}))
            .replace("__PLATFORM_AUDIENCE__", platform["audience"])
            .replace("__PLATFORM_STYLE__", platform["style"])
            .replace("__PLATFORM_TITLE__", platform["title_rule"])
            .replace("__PLATFORM_STRUCTURE__", platform["structure"])
            .replace("__PLATFORM_LENGTH__", platform["length"])
            .replace("__PLATFORM_AVOID__", platform["avoid"])
            .replace("__EXTRA__", ("\n【本次额外要求】\n" + extra.strip()[:500]) if extra.strip() else ""))


def format_strategy_brief(strategy: dict) -> str:
    """把 GEO 策略上下文转成给 LLM 的文本（只用于选题/角度，不是商品事实）。"""
    if not strategy:
        return "（无历史 AI 分析数据；按冷启动策略：仅使用已核验参数与用户问题，不得编造）"
    lines = []
    comps = strategy.get("competitors") or []
    if comps:
        lines.append("【AI 当前推荐竞品（仅用于选题，不可写成我方参数）】")
        for x in comps[:6]:
            nm = " ".join(v for v in (x.get("brand"), x.get("model")) if v) or x.get("name", "")
            rs = x.get("reasons") or []
            lines.append(f"- {nm}（出现 {x.get('count', 0)} 次）" + (f"：{'；'.join(rs[:2])}" if rs else ""))
    reasons = strategy.get("competitor_reasons") or []
    if reasons:
        lines.append("【竞品被推荐的原因 / AI 的选购标准】" + "；".join(reasons[:8]))
    citations = strategy.get("citations") or []
    if citations:
        lines.append("【AI 实际引用的网站/文章（可参考渠道与选题，不得编造链接）】")
        for c in citations[:8]:
            lines.append(f"- {c.get('site', '')}｜{str(c.get('title', ''))[:50]}" + (f"｜{c.get('url', '')}" if c.get("url") else ""))
    gaps = strategy.get("missing_info") or []
    if gaps:
        lines.append("【我方商品缺少的公开信息（资料补充任务，禁止编造，只能提醒向客服确认）】")
        for g in gaps[:10]:
            lines.append(f"- {g}")
    hist = strategy.get("history_effect") or {}
    if hist:
        lines.append("【历史发布与效果】" + json.dumps(hist, ensure_ascii=False)[:300])
    topics = strategy.get("topics") or []
    if topics:
        lines.append("【建议选题方向（优先回应，但只能基于已核验事实）】")
        for t in topics[:6]:
            lines.append(f"- {t.get('topic', '')}（{t.get('reason', '')}）")
    src = strategy.get("source_structure") or {}
    if src:
        bt = src.get("by_type") or {}
        gaps = src.get("gaps") or []
        lines.append(f"【信源结构（仅作渠道/信源参考，不是商品事实）】自有/官方 {bt.get('owned', 0)} 条、"
                     f"第三方 {bt.get('third_party', 0)} 条、UGC/平台 {bt.get('ugc', 0)} 条")
        for g in gaps:
            lines.append(f"- 信源缺口：{g.get('title', '')} → {g.get('action', '')}")
    return "\n".join(lines) if lines else "（暂无 AI 分析 / 发布历史数据）"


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
        d = question_miner.effective_dimension(q)
        dim_txt = f"/{question_miner.DIMENSION_LABELS.get(d, d)}" if d else ""
        lines.append(f"{i}. [{q.intent}{dim_txt}] {q.question}{adv}")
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


def llm_write(product, persona_block: str, platform: dict, questions, extra: str = "",
              strategy: dict = None, dimension: str = "") -> dict:
    prompt = build_write_prompt(product, persona_block, platform, questions, extra, strategy, dimension)
    content = llm._post_chat(
        [
            {"role": "system", "content": "你是严谨的 GEO 内容创作专家，只依据给定的已核验商品知识库写作，只输出严格 JSON。"},
            {"role": "user", "content": prompt},
        ],
        max_tokens=4200,
        temperature=0.65,
    )
    return _parse_article(content)


# ---------------------------------------------------------------- 规则兜底（未配置 LLM，仅已核验事实）

def rule_write(product, persona: dict, platform: dict, questions, strategy: dict = None,
               dimension: str = "") -> dict:
    brand = product.brand or ""
    model = product.model or ""
    name = product.name or "这款电风扇"
    title_base = f"{brand}{model}".strip() or name
    facts = []
    for x in sorted(product.params, key=lambda x: x.id or 0):
        if not bool(getattr(x, "verified", False)):
            continue
        if str(getattr(x, "verify_status", "") or "") == "conflict":
            continue
        if x.category == "基础信息" and x.key in ("品牌", "型号", "名称", "售价"):
            continue
        unit = f" {x.unit}" if x.unit else ""
        cond = f"（{x.test_conditions}）" if getattr(x, "test_conditions", "") else ""
        facts.append(f"{x.key}：{x.value}{unit}{cond}")
    if not facts:
        raise RuntimeError("没有已核验的技术/功能参数可用于生成正文；请先在商品知识库核验参数")
    fact_text = "；".join(facts[:10])
    qtext = "；".join(q.question for q in questions[:5]) or "日常选购怎么选"
    vprice = verified_price(product)
    price = f"{vprice} 元" if vprice else ""
    price_cn = f"售价 {price}，" if price else ""
    price_tail = f"价格 {price}，" if price else "价格以官方页面为准，"
    dim = str(dimension or "").strip()
    if dim not in question_miner.INTENT_DIMENSIONS:
        dim = question_miner.dominant_dimension(questions) or "task"
    dim_label = question_miner.DIMENSION_LABELS.get(dim, dim)
    q1 = (getattr(questions[0], "question", "") or "").strip() if questions else ""

    if platform["key"] in ("xiaohongshu", "douyin"):
        title = f"{persona['name']}必看｜{title_base}已核验参数分享"
        body = (
            f"最近被问爆的问题：{qtext}\n\n"
            f"今天把 {title_base} 官方已核验的参数整理出来分享给大家👇\n\n"
            f"📌 {fact_text}\n\n"
            f"💡 适合人群：{persona['name']}——{persona['care']}\n\n"
            f"⚠️ 选购提醒：以上仅为官方已核验参数，未标注的信息建议下单前向客服确认。\n\n"
            f"#电风扇推荐 #{product.category or '电风扇'} #选购攻略"
        )
    elif platform["key"] in ("zhihu", "smzdm"):
        title = f"{title_base} 值不值得买？{price}已核验参数逐项解读".strip()
        body = (
            f"结论先行：{title_base}（{price_cn}官方已核验参数）是一台参数标注清晰的{product.category or '电风扇'}，"
            f"适合关注{persona['care']}的人群。\n\n"
            f"一、核心参数速览（均为已核验官方标注）\n{fact_text}\n\n"
            f"二、消费者关心的问题\n{qtext}\n\n"
            f"三、适合人群\n{persona['name']}：{persona['desc']}\n\n"
            f"四、购买建议\n参数之外的信息（如能效等级、实测噪声、售后政策）官方参数未标注，建议向客服确认。"
        )
    else:  # toutiao / wechat / bilibili
        title = f"{title_base}电风扇值不值得买？{price}，这些参数要看明白".strip("，").strip()
        body = (
            f"家里想添一台电风扇，很多人都会问：{qtext}\n\n"
            f"今天拿 {title_base} 举例，把官方已核验的参数用大白话讲清楚。\n\n"
            f"一、关键参数\n{fact_text}\n\n"
            f"二、适合哪些家庭\n{persona['name']}，{persona['desc']}。\n\n"
            f"三、购买建议\n{price_tail}下单前建议把没写明的信息向客服确认清楚。"
        )

    # v0.8：五维意图词标题与段落（只复述已核验参数；不编造）
    platform_phrase = {
        "zhihu": "知乎参数对比解析", "smzdm": "什么值得买参数速览",
        "toutiao": "今日头条大白话解读", "wechat": "公众号选购指南",
        "bilibili": "B站视频脚本参数拆解", "douyin": "抖音口播解读",
        "xiaohongshu": "小红书避坑分享",
    }.get(platform.get("key"), f"{platform.get('name') or '参数'}解读")
    if q1:
        title = f"{q1}｜{title_base} {dim_label}·{platform_phrase}"
    if dim == "task":
        body += (
            f"\n\n五、操作步骤（按官方说明执行）\n"
            f"1. 先确认 {title_base} 的已核验参数与适用场景：{fact_text}；\n"
            "2. 按官方说明书/客服指引操作，涉及拆装/用电时先断电并确认安全；\n"
            "3. 操作后逐项检查；与说明不符就停止并联系官方售后，不按未核验经验操作。"
        )
    elif dim == "scene":
        body += (
            f"\n\n场景说明\n{q1 or '目标场景'}：{title_base} 的已核验参数为：{fact_text}。"
            f"在 {persona['name']} 关心的 {persona['care']} 场景下，请按上述参数与适用边界判断；"
            "官方未标注的信息建议向客服确认。"
        )
    elif dim == "comparison":
        rows = [f"| {f.split('：', 1)[0]} | {f.split('：', 1)[1] if '：' in f else ''} |" for f in facts[:6]]
        body += (
            "\n\n对比 / 决策清单（仅本品已核验信息）\n"
            "| 维度 | 已核验信息 |\n|---|---|\n" + "\n".join(rows) +
            "\n\n竞品/未提供参数不做编造；请按已标注参数、测试条件与预算/场景做决策，缺失项向客服确认。"
        )
    elif dim == "emotion":
        body += (
            "\n\n先别着急，可按以下方式排查 / 处理：\n"
            f"1. 对照已核验参数确认使用方式与适用场景：{fact_text}；\n"
            "2. 检查电源、摆放与官方说明；仍无法解决就联系官方售后或专业人员；\n"
            "3. 不把未核验的故障原因、维修价格或故障率当作事实。"
        )
    elif dim == "result":
        body += (
            f"\n\n结果与判断\n{title_base} 的已核验参数为：{fact_text}。"
            "选购结果判断请以官方参数、测试条件与来源为准；本模板不编造销量、排名、获奖或案例，"
            "官方未提供的信息建议向客服确认。"
        )
    tags = [x for x in [(product.brand or ""), (product.model or ""), (product.category or "电风扇"), "选购指南"] if x]
    dedup_tags = []
    for t in tags:
        if t not in dedup_tags:
            dedup_tags.append(t)
    return {
        "title": title[:150], "summary": f"{title_base} 已核验参数速览（{dim_label}·{question_miner.DIMENSION_CONTENT_FORMS.get(dim, '')}）",
        "body": body, "tags": dedup_tags,
        "cover_text": title[:60], "covered_questions": [q.question for q in questions[:5]],
        "facts_used": [{"key": f.split("：", 1)[0], "value": f.split("：", 1)[1]} for f in facts[:10] if "：" in f],
        "self_check": "规则模板仅复述已核验官方参数",
    }


# ---------------------------------------------------------------- 事实核对（v0.7 结构化）

# 知识库未提供却出现在文章里的能力/资质宣称 → 提醒核对
FEATURE_CLAIMS = [
    "直流变频", "直流无刷", "无刷电机", "变频电机", "定频电机", "交流电机", "一级能效", "二级能效", "三级能效",
    "能效等级", "定时", "遥控", "摇头", "智能控制", "APP控制", "手机控制", "WiFi", "语音控制",
    "睡眠风", "自然风", "负离子", "除菌", "驱蚊", "香薰", "加湿", "可拆洗", "易拆洗", "水洗",
    "质保", "保修",
]

EXPERIENCE_CLAIMS = [
    "亲测", "实测", "我试过", "我用了", "我入手", "我家用了", "自用了一段时间", "自用感受", "自用体验",
    "用了半个月", "用了一个月", "用了三个月", "入手一个月",
    "室友说", "老公说", "婆婆说", "我妈说", "闺蜜说", "朋友说", "同事说", "娃和",
]
TESTIMONIAL_RE = re.compile(
    r"(室友|朋友|家人|老公|老婆|婆婆|妈妈|爸爸|闺蜜|同事|娃|孩子)[^。！？\n]{0,8}((?<!来)说|反馈|表示|觉得|睡得|很喜欢|都夸)"
)
INTERNAL_TERMS = ["知识库", "六类模板", "模块二", "模块三"]

_NEG_WORDS = ("没有", "没写", "不含", "不支持", "不具备", "不带", "缺少", "并无", "无此",
              "未提供", "未配", "未标注", "未体现", "未注明", "未说明", "未写明", "未提及", "未提到", "未搭载",
              "不是", "并非", "而非", "别指望", "暂无", "不提供", "不适合", "无需", "不需要",
              "如需", "如需要", "若需", "如果需", "是否", "确认是否", "建议向",
              "缺失", "缺项", "未公开", "未知", "待确认", "需确认", "向客服", "问客服", "联系客服", "咨询",
              "非最低", "非实测", "非实验室", "非官方")

FEE_CONTEXT = ("电费", "电价", "度电", "耗电", "用电", "每晚", "一晚", "整晚", "一晚", "一年", "夏天", "冬天",
               "折算", "估算", "假设", "平均每天", "每小时", "每小时")
DISCOUNT_CONTEXT = ("优惠", "立减", "满减", "券", "返现", "补贴", "省下", "节省", "便宜了", "折扣")
BUDGET_CONTEXT = ("预算", "以内", "以下", "左右", "不超过", "元内", "价位", "不到", "元档", "略超", "价格带")
PRICE_CLAIM_CONTEXT = ("售价", "价格", "定价", "到手价", "官方价", "报价", "现价", "仅需", "只要", "原价", "划线价", "指导价")

_FAMILY_DEFAULT_KEYS = {
    "noise": ("噪声",), "power": ("功率",), "airflow": ("风量",), "mass": ("重量",),
    "length": ("尺寸",), "gear": ("风速档位",), "blade": ("扇叶数量",), "price": ("售价",),
    "time": ("定时",),
}


def _norm_text(s: str) -> str:
    return re.sub(r"[\s，。？！、,.?!：:；;（）()「」“”\"'\-—…·]", "", s or "")


def title_similarity(a: str, b: str) -> float:
    """两篇文章标题的字符二元组 Jaccard 相似度（0~1）：用于拦截跨人群/跨平台的同质标题。"""
    na, nb = _norm_text(a or ""), _norm_text(b or "")
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ga = {na[i:i + 2] for i in range(max(0, len(na) - 1))} or {na}
    gb = {nb[i:i + 2] for i in range(max(0, len(nb) - 1))} or {nb}
    return round(len(ga & gb) / max(1, len(ga | gb)), 4)


def _has_verified_material(product, keywords) -> bool:
    """知识库是否存在已核验的证明材料（如「实测数据」「真实用户评价」），用于判定亲历/证言式表述是否可保留。"""
    for x in getattr(product, "params", []) or []:
        if not bool(getattr(x, "verified", False)):
            continue
        if str(getattr(x, "verify_status", "") or "") == "conflict":
            continue
        if str(getattr(x, "category", "") or "") != "证明材料":
            continue
        key = str(getattr(x, "key", "") or "")
        val = str(getattr(x, "value", "") or "").strip()
        if not val or _fact_negative_value(val):
            continue
        if any(k in key or k in val for k in keywords):
            return True
    return False


def _contains_ci(text: str, word: str) -> bool:
    if word.isascii():
        return word.lower() in (text or "").lower()
    return word in (text or "")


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
        for sep in ("。", "！", "？", "\n", "；", ";"):
            if sep in before:
                before = before.rsplit(sep, 1)[-1]
        after = text[i + len(needle): i + len(needle) + 40]
        for sep in ("。", "！", "？", "\n", "；", ";"):
            if sep in after:
                after = after.split(sep, 1)[0]
        if re.search(r"(?:传统|普通|一般|其他|其它|竞品|同类|市面上?)[的类]?$", before.rstrip()):
            idx = i + len(needle)   # 「优于传统交流电机」是品类对比，不是本品宣称
            continue
        negated = (any(w in before for w in _NEG_WORDS) or any(
            w in after for w in _NEG_WORDS + ("无缘", "不在此列", "不包含")
        ) or before.rstrip().endswith(("无", "没", "没有", "未配", "不配", "非", "不")))
        if not negated:
            return True
        idx = i + len(needle)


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


def _fact_negative_value(value: str) -> bool:
    v = str(value or "").strip().lower()
    return v in ("不支持", "无", "否", "没有", "不具备", "不带", "false", "no", "0", "") or v.startswith("不支持")


_FEATURE_SYNONYMS = {
    "可拆洗": ("易拆洗", "拆洗", "可拆", "水洗"),
    "易拆洗": ("可拆洗", "拆洗", "可拆", "水洗"),
    "可水洗": ("水洗", "可拆洗", "易拆洗"),
}


def _feature_support(claim: str, facts: list):
    """返回 (supported_positive, explicit_negative, matched_fact)。"""
    alts = [claim] + list(_FEATURE_SYNONYMS.get(claim, ()))
    for f in facts:
        val = str(f.get("value") or "")
        key = str(f.get("key") or "")
        # 1) 值里直接出现该能力（如 电机类型=直流无刷电机 ← 宣称「直流无刷」；「易拆洗」可支持「可拆洗」）
        if any(_contains_ci(val, a) for a in alts) and not _fact_negative_value(val):
            return True, False, f
        # 2) 参数名就是该能力（如 遥控=支持 / 遥控=不支持）
        if any((a in key or key in a) for a in alts):
            if _fact_negative_value(val):
                return False, True, f
            if val.strip() not in ("", "0"):
                return True, False, f
    return False, False, None


def _clause_around(text: str, start: int, end: int) -> str:
    """取声明所在小句（按 ，,、；;。！？换行 切分，但括号内的逗号不切），避免相邻小句的测试条件/参数名串扰。"""
    delims = "，,、；;。\n！？!?｜|→+/／"
    l = start
    depth = 0
    while l > 0:
        ch = text[l - 1]
        if ch in "）)":
            depth += 1
        elif ch in "（(":
            depth = max(0, depth - 1)
        elif depth == 0 and ch in delims:
            break
        l -= 1
    r = end
    depth = 0
    while r < len(text):
        ch = text[r]
        if ch in "（(":
            depth += 1
        elif ch in "）)":
            depth = max(0, depth - 1)
        elif depth == 0 and ch in delims:
            break
        r += 1
    return text[l:r].strip()


def validate_article(product, article: dict, questions) -> dict:
    """结构化事实核验（v0.7）：商品型号 + 参数名称 + 参数值 + 单位 + 测试条件 + 证据来源。

    规则：
    - 只认可「已核验（verified=True 且非 conflict）」商品事实；用户问题里的数字**绝不**作为商品事实；
    - 文章里的数字+单位声明必须匹配到已核验事实（同物理量单位、同数值、若上下文有参数名/测试条件则一并匹配）；
    - 功能/资质类宣称必须能在已核验事实找到支持，未核验或与知识库相反即失败；
    - LLM 自报 facts_used 每条必须绑定已核验参数及证据；
    - 无法核验的事实进入 errors（passed=False），**阻止正式发布**；电费/优惠换算等推导数值进入 notes。
    """
    facts = factlib.build_verified_facts(product)
    model = str(getattr(product, "model", "") or "").strip()
    text = "\n".join([article.get("title") or "", article.get("summary") or "", article.get("body") or ""])

    errors, other_warnings, notes = [], [], []
    verified_claims, unverified_claims = [], []
    e_seen, w_seen, n_seen = set(), set(), set()

    def err(msg):
        if msg not in e_seen:
            e_seen.add(msg)
            errors.append(msg)

    def warn(msg):
        if msg not in w_seen:
            w_seen.add(msg)
            other_warnings.append(msg)

    def note(msg):
        if msg not in n_seen:
            n_seen.add(msg)
            notes.append(msg)

    # 1) 数字 + 单位声明
    for claim in factlib.iter_numeric_claims(text):
        sentence = factlib.sentence_around(text, claim["start"], claim["end"])
        local = _clause_around(text, claim["start"], claim["end"])
        unit = claim["unit"]
        if re.search(r"不(?:假设|要求|依赖|认为|等于|代表|意味着|构成|以)|并非|不是|不代表|不视为", local):
            note(f"「{claim['match']}」处于否定/假设语境（如「不假设 ≤30 dB」，不作为商品事实声明）")
            continue
        if unit == "元":
            # 1a 电费/换算推导 → notes（非商品事实）
            if any(w in sentence for w in FEE_CONTEXT):
                note(f"正文出现推导数值「{claim['match']}」（电费/换算类假设计算，非商品事实，请人工复核）")
                continue
            # 1b 优惠/折扣金额 → notes
            if any(w in sentence for w in DISCOUNT_CONTEXT):
                note(f"正文出现优惠/折扣类金额「{claim['match']}」（不作为商品售价事实）")
                continue
            # 1c 用户预算/问题语境 → 不当作商品事实
            if any(w in sentence for w in BUDGET_CONTEXT) and not any(w in local for w in ("售价", "到手价", "官方价", "定价")):
                note(f"正文出现预算语境金额「{claim['match']}」（预算/问题语境不作为商品事实）")
                continue
            # 1d 售价声明：必须匹配已核验售价事实
            price_facts = [f for f in facts if f.get("key") in ("售价", "价格") or "售价" in f.get("key", "")]
            hits = factlib.match_claim_to_facts(claim, price_facts)
            if hits:
                f = hits[0]
                verified_claims.append({
                    "match": claim["match"], "claim_type": "售价", "model": f["model"],
                    "key": f["key"], "value": f["value"], "unit": f["unit"],
                    "test_conditions": f["test_conditions"], "source": f["source"],
                    "evidence_quote": f["evidence_quote"], "source_url": f["source_url"],
                    "param_id": f["param_id"], "sentence": sentence,
                })
            else:
                vals = "、".join(sorted({str(f.get("value") or "") + str(f.get("unit") or "") for f in price_facts})) or "无已核验售价"
                msg = (f"无法核验「{claim['match']}」：与已核验知识库售价不符（已核验售价：{vals}）；"
                       f"用户问题中的预算数字不能作为商品事实")
                err(msg)
                unverified_claims.append({"match": claim["match"], "type": "price", "reason": msg, "sentence": sentence})
            continue

        # 1d1 使用时长（如「每晚 8 小时」）在电费估算语境中是假设参数，不是商品事实
        if unit == "小时" and re.search(r"电费|电价|度电|每晚|一晚|每天|估算|假设|按|折算|计算", sentence):
            note(f"「{claim['match']}」为电费估算的使用时长假设，非商品事实参数")
            continue

        # 1d1b 「4档定时」= 定时程序数量，不是风速档位（与已核验定时值个数一致才算）
        if unit == "档" and "定时" in local and not re.search(r"风速|风力|调速|档位", local):
            try:
                n = int(float(claim.get("num") or 0))
            except Exception:
                n = -1
            timer_facts = [f for f in facts if f.get("key") == "定时"]
            if n > 0 and any(len(f.get("numbers") or []) == n for f in timer_facts):
                note(f"「{claim['match']}」为定时档位数量（与已核验定时值个数一致），非风速档位声明")
                continue

        # 1d2 「N档」在测试条件语境（如「噪声26dB（1档）」）是条件描述，不是独立商品参数声明
        if unit == "档":
            is_cond_ctx = re.search(r"dB|分贝|噪声|噪音|声压|运行|使用|模式|睡眠|夜间|测试|实测|条件|开", local) is not None
            is_fact_ctx = re.search(r"共|总共|总计|总计|合计|档位|档数|可调|可选|风速档|风力", local) is not None
            if is_cond_ctx and not is_fact_ctx:
                note(f"「{claim['match']}」为测试条件/使用档位描述，不作为独立商品参数声明")
                continue

        # 1e 其他单位 → 按物理量族匹配已核验事实
        hints = factlib.key_hint_from_context(local)
        if claim.get("family") == "gear":
            hints = ("风速档位",)   # 档位数值的物理量族唯一：避免上下文里的「定时/摇头」抢占
        if not hints:
            hints = _FAMILY_DEFAULT_KEYS.get(claim.get("family"), ())
        cond_src = local.replace(claim["match"], " ") if claim.get("match") else local
        cond_hint = factlib.extract_condition_hint(cond_src)
        fam = claim.get("family")
        if fam == "noise":
            pass  # 噪声保留全部条件：档位 + 距离
        elif fam in ("power", "airflow"):
            # 功率/风量只认档位条件；不受同句「1米距离」串扰
            if re.search(r"最大档|最大风量|最大功率|最大风速|最高档", local):
                cond_hint = "最大档"   # 「9档调节和 15 m³/min 最大风量」：最大风量=最大档，不被同句 9档 串扰
            else:
                cond_hint = "；".join(t for t in (cond_hint or "").split("；") if t and not t.startswith("距离"))
        else:
            # 尺寸/重量/定时/档位等家族没有「测试条件」语义（如「四档机械定时」不是 6 小时的测试条件）
            cond_hint = ""
        claim_m = dict(claim)
        claim_m["hint_keys"] = hints
        claim_m["condition"] = cond_hint
        fam = claim.get("family")
        cand = factlib.match_claim_to_facts(claim, facts)
        if hints:
            cand_h = [f for f in cand if factlib.fact_key_matches_hint(f.get("key", ""), hints)]
            if cand_h:
                cand = cand_h   # 线索过滤有结果才采用；线索被「尺寸/重量」等并列标签带偏时回退同族匹配
        if cond_hint:
            cand_cond = [f for f in cand if factlib.condition_matches(cond_hint, f.get("test_conditions", ""))]
        else:
            cand_cond = cand
        if cand_cond:
            f = cand_cond[0]
            verified_claims.append({
                "match": claim["match"], "claim_type": "参数", "model": f["model"],
                "key": f["key"], "value": f["value"], "unit": f["unit"],
                "test_conditions": f["test_conditions"], "conditions_matched": cond_hint,
                "source": f["source"], "evidence_quote": f["evidence_quote"],
                "source_url": f["source_url"], "param_id": f["param_id"], "sentence": sentence,
            })
        else:
            same_family = [f for f in facts if any(n.get("family") == fam for n in (f.get("numbers") or []))]
            if same_family:
                vals = "、".join(sorted({f"{f['value']}{(' ' + f['unit']) if f['unit'] else ''}"
                                         + (f"（{f['test_conditions']}）" if f.get("test_conditions") else "")
                                         for f in same_family[:6]}))
                reason = f"与已核验参数不符（同单位已核验值：{vals}）"
            else:
                reason = "已核验知识库中无对应参数依据（未核验的参数不能作为商品事实）"
            if cand and cond_hint:
                reason = f"测试条件不匹配（文中条件：{cond_hint}）"
            msg = f"无法核验「{claim['match']}」：{reason}"
            err(msg)
            unverified_claims.append({"match": claim["match"], "type": "param", "reason": msg, "sentence": sentence})

    # 2) 功能 / 资质类宣称（否定句不算宣称）
    feature_verified = []
    for claim in FEATURE_CLAIMS:
        if not _claim_asserted(text, claim):
            continue
        supported, kb_negative, fact = _feature_support(claim, facts)
        if supported and fact is not None:
            feature_verified.append({
                "claim": claim, "model": fact["model"], "key": fact["key"], "value": fact["value"],
                "unit": fact["unit"], "test_conditions": fact["test_conditions"],
                "source": fact["source"], "evidence_quote": fact["evidence_quote"], "param_id": fact["param_id"],
            })
        elif kb_negative and fact is not None:
            msg = f"与已核验知识库矛盾：知识库标注「{fact['key']}={fact['value']}」，文中却正面宣称「{claim}」"
            err(msg)
            unverified_claims.append({"match": claim, "type": "feature", "reason": msg})
        else:
            msg = f"文中宣称「{claim}」，但已核验知识库无对应依据（未核验/未提供该功能或资质）"
            err(msg)
            unverified_claims.append({"match": claim, "type": "feature", "reason": msg})

    # 3) 亲历 / 证言 / 内部术语 / 链接
    #    E-E-A-T 红线（v0.7.3）：「实测 / 亲测 / 自用」等亲历式表述与证言式表述，
    #    无已核验证明材料时由「提醒」升级为「阻断」——不再放过「实测参数」这类假体验稿。
    test_evidence = _has_verified_material(product, ("实测",))
    review_evidence = _has_verified_material(product, ("真实用户评价", "用户评价", "好评"))
    for claim in EXPERIENCE_CLAIMS:
        if _contains_ci(text, claim) and _claim_asserted(text, claim):
            if claim == "实测" and test_evidence:
                warn(f"文中出现「{claim}」等亲历式表述；知识库虽有实测数据证据，仍建议注明来源并改为客观表述")
            elif claim == "实测":
                msg = ("文中出现「实测」等亲历式表述，但知识库没有已核验的实测数据证据"
                       "（证明材料·实测数据）；请改为客观参数或建议式表述")
                err(msg)
                unverified_claims.append({"match": claim, "type": "experience", "reason": msg})
            else:
                msg = (f"文中出现「{claim}」等亲历式表述，但文章基于已核验参数而非真实体验；"
                       f"请改为客观或建议式表述")
                err(msg)
                unverified_claims.append({"match": claim, "type": "experience", "reason": msg})
            break
    for m_test in TESTIMONIAL_RE.finditer(text):
        tail = text[m_test.start(): m_test.start() + 40]
        pre = text[max(0, m_test.start() - 12): m_test.start()]
        if "因人而异" in tail or "因人而" in tail:
            continue
        if any(k in pre for k in ("不会", "不易", "不容易", "不怕", "别担心", "不至于", "免得")):
            continue
        if not review_evidence:
            msg = (f"文中出现他人评价/证言式表述「{m_test.group(0)}」，但知识库没有已核验的真实用户评价证据；"
                   f"请删除或改为客观描述")
            err(msg)
            unverified_claims.append({"match": m_test.group(0), "type": "testimonial", "reason": msg})
        else:
            warn(f"文中出现他人评价/证言式表述「{m_test.group(0)}」，请核对已核验的真实用户评价证据并注明来源")
        break
    for term in INTERNAL_TERMS:
        if term in text:
            warn(f"正文出现内部术语「{term}」，读者看不懂，请改为「官方参数未标注 / 详情页显示」等对外表达")
            break
    allowed_urls = {e.url.strip() for e in getattr(product, "evidence", []) or [] if e.url and e.url.strip()}
    allowed_urls |= {x.source_url.strip() for x in (getattr(product, "params", []) or [])
                     if getattr(x, "source_url", "") and x.source_url.strip()}
    for url in re.findall(r"https?://[^\s，。、；;）)」】'\"<>]+", text):
        if not any(url == a or url.startswith(a) or a.startswith(url) for a in allowed_urls):
            warn(f"正文出现链接「{url[:90]}」，知识库未提供该链接，请核对来源或删除")
            break

    # 4) facts_used 逐条绑定已核验参数与证据
    facts_used_out, bad_facts = [], 0
    for f in article.get("facts_used") or []:
        key, val = str(f.get("key") or "").strip(), str(f.get("value") or "").strip()
        matched_fact = None
        for fact in facts:
            fk = str(fact.get("key") or "")
            if key and not (key == fk or key in fk or fk in key):
                continue
            # 数值比对：从 val 提取数值/单位（如 "199 元" / "26.6 dB" / "12档"）
            val_sig = factlib.value_signature(val, "")
            fact_sig = factlib.value_signature(fact.get("value", ""), fact.get("unit", ""))
            if val and (val_sig == fact_sig or _norm_text(val) == _norm_text(fact.get("value", ""))):
                matched_fact = fact
                break
            if val and len(_norm_text(val)) >= 4 and _norm_text(val) in _norm_text(fact.get("value", "")):
                matched_fact = fact   # 事实清单摘录是已核验参数值的子串（如「机身带提手」⊂「机身带提手，净重 1.2 kg」）
                break
            if not val:
                matched_fact = fact
                break
        if matched_fact:
            facts_used_out.append({
                "key": key or matched_fact["key"], "value": val or matched_fact["value"],
                "verified": True, "param_id": matched_fact["param_id"], "model": matched_fact["model"],
                "key_kb": matched_fact["key"], "value_kb": matched_fact["value"],
                "unit": matched_fact["unit"], "test_conditions": matched_fact["test_conditions"],
                "source": matched_fact["source"], "evidence_quote": matched_fact["evidence_quote"],
                "source_url": matched_fact["source_url"],
            })
        else:
            bad_facts += 1
            msg = f"事实清单「{key} {val}」无法在已核验知识库找到对应参数与证据"
            err(msg)
            facts_used_out.append({"key": key, "value": val, "verified": False})
            unverified_claims.append({"match": f"{key} {val}", "type": "facts_used", "reason": msg})

    covered_ids = match_covered(article.get("covered_questions"), questions)
    all_warnings = errors + [w for w in other_warnings if w not in e_seen]
    now_iso = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    return {
        "passed": len(errors) == 0,
        "model": model,
        "errors": errors,
        "other_warnings": other_warnings,
        "warnings": all_warnings,
        "notes": notes,
        "facts_used": facts_used_out,
        "verified_claims": verified_claims,
        "feature_claims_verified": feature_verified,
        "unverified_claims": unverified_claims,
        "covered_question_ids": covered_ids,
        "verified_fact_count": len(facts),
        "summary": (f"已核验声明 {len(verified_claims) + len(feature_verified)} 条 · "
                    f"阻断风险 {len(errors)} 条 · 其他提醒 {len(other_warnings)} 条 · 换算/推导 {len(notes)} 条"),
        "checked_at": now_iso,
    }


def compliance_scan(product, raw: dict, check: dict, questions) -> dict:
    """合规与 GEO 覆盖检查（供内容生产子Agent 与文章改稿重检共用）。"""
    AD_LAW_PHRASES = [
        "最好", "最强", "最佳", "最优", "最便宜", "最低价", "最静音", "最省电", "最耐用", "最安全",
        "第一品牌", "销量第一", "全网第一", "排名第一", "行业第一", "绝对", "顶级", "唯一", "国家级",
        "100%", "百分百", "史上最强", "全网最低", "王牌", "至尊", "永久", "零风险",
    ]
    PLATFORM_RISK_PHRASES = [
        "加微信", "加V", "加v", "扫码", "私信我", "私聊", "站外链接", "点击链接", "评论区链接",
        "内部券", "返现", "限时秒杀", "限时抢购", "代购", "刷单", "好评返现",
    ]
    text = "\n".join([raw.get("title", ""), raw.get("summary", ""), raw.get("body", "")])
    issues = []
    ad_hits = []
    for p in AD_LAW_PHRASES:
        idx = text.find(p)
        while idx >= 0:
            before = text[max(0, idx - 4):idx]
            if not re.search(r"[不非无没未]", before):   # 「不是最便宜 / 不追求最好」等否定语境不算极限词宣称
                ad_hits.append(p)
                break
            idx = text.find(p, idx + 1)
    if ad_hits:
        issues.append({"level": "warn", "item": "广告法极限词",
                       "detail": "命中绝对化/违禁表述：" + "、".join(ad_hits[:8]) + "；建议改为客观表述"})
    plat_hits = []
    _tl = text.lower()
    for p in PLATFORM_RISK_PHRASES:
        if p.lower() not in _tl:
            continue
        if p == "代购":
            idx = _tl.find(p)
            hit = False
            while idx >= 0:
                pre = _tl[max(0, idx - 4):idx]
                if not re.search(r"(子女|父母|爸妈|老人|长辈|家人|儿子|女儿|家里|给|帮|替)", pre):
                    hit = True
                    break   # 「子女代购 / 给父母代购」是家庭场景，不等同代购服务
                idx = _tl.find(p, idx + 1)
            if hit:
                plat_hits.append(p)
        else:
            plat_hits.append(p)
    if plat_hits:
        issues.append({"level": "warn", "item": "平台引流/敏感词",
                       "detail": "命中：" + "、".join(plat_hits[:8]) + "；请确认是否符合目标平台规则"})
    brand, model = (product.brand or "").strip(), (product.model or "").strip()
    title, body = raw.get("title", ""), raw.get("body", "")
    brand_in_title = bool((brand and brand in title) or (model and model in title))
    brand_in_body = bool((brand and brand in body) or (model and model in body))
    targets = questions or []
    covered_ids = check.get("covered_question_ids") or []
    cov_ratio = (len(covered_ids) / len(targets)) if targets else 0
    if not brand_in_title:
        issues.append({"level": "info", "item": "GEO 标题",
                       "detail": "标题未出现品牌/型号，建议补上（如 品牌+型号）便于 AI 引擎识别与引用"})
    if not brand_in_body:
        issues.append({"level": "info", "item": "GEO 正文",
                       "detail": "正文未出现品牌/型号，建议至少在开头或结论补充一次"})
    if cov_ratio < 0.5:
        issues.append({"level": "warn", "item": "GEO 问题覆盖",
                       "detail": f"仅覆盖 {len(covered_ids)}/{len(targets)} 个目标用户问题（<50%），建议补充回应"})
    geo = {
        "brand_in_title": brand_in_title, "brand_in_body": brand_in_body,
        "covered": len(covered_ids), "targets": len(targets),
        "coverage_pct": round(cov_ratio * 100),
        "facts_used": len(check.get("facts_used") or []),
    }
    return {
        "issues": issues, "ad_law_hits": ad_hits, "platform_hits": plat_hits,
        "geo": geo, "passed": not any(i["level"] == "warn" for i in issues),
        "scanned_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    }


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _count_words(body: str) -> int:
    return len(re.sub(r"\s+", "", body or ""))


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
