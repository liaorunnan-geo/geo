# -*- coding: utf-8 -*-
"""用户问题挖掘 Agent（模块二）。

基于商品知识库（唯一事实来源）调用 LLM 生成「消费者会问 AI」的问题：
7 类意图（价格/静音/节能/场景/对比/选购/功能），第一轮 30~50 个，
并选出最匹配商品优势的 5~10 个重点问题。未配置 LLM 时回退规则模板。
"""
import json
import os
import re
from datetime import datetime

from ..db import SessionLocal
from ..models import CollectionJob, Product, UserQuestion
from ..templates import CATEGORIES, QUESTION_INTENTS
from . import llm

TARGET_MAX = 50
KEY_MIN, KEY_MAX = 5, 10
PER_INTENT_MAX = 8

# ---- v0.8 意图词五维（参考 BV1vdb36vEGT p8：从 SEO 长尾词到 GEO 意图词）----
INTENT_DIMENSIONS = ["task", "scene", "comparison", "emotion", "result"]
DIMENSION_LABELS = {
    "task": "任务", "scene": "场景", "comparison": "比较与决策",
    "emotion": "情感与求助", "result": "结果与定义",
}
DIMENSION_CONTENT_FORMS = {
    "task": "保姆级实操手册/分步教程",
    "scene": "场景化叙事/故事/指南",
    "comparison": "对比文/评测",
    "emotion": "情绪安抚+应急预案",
    "result": "成功案例/逆袭故事/新品发布/排行榜",
}
DIMENSION_CHANNELS = {
    "task": "官网、百度百家、百度经验、知乎、小红书",
    "scene": "小红书、公众号、携程、马蜂窝等",
    "comparison": "什么值得买、B站、行业垂直媒体",
    "emotion": "公众号、小红书、豆瓣小组、微博、百度贴吧",
    "result": "新闻媒体、雪球、领英、知识星球",
}
# 视频渠道映射到系统现有平台 key（用于平台策略按五维推荐；视频里的其他渠道通过 channel_suggestion 文本提示）
DIMENSION_PLATFORM_KEYS = {
    "task": ["zhihu", "xiaohongshu", "wechat"],
    "scene": ["xiaohongshu", "wechat", "douyin"],
    "comparison": ["smzdm", "bilibili", "zhihu"],
    "emotion": ["wechat", "xiaohongshu", "douyin"],
    "result": ["toutiao", "wechat", "zhihu"],
}
DIMENSION_WRITE_RULES = {
    "task": "写成保姆级分步教程：准备/前置条件 → 编号步骤 1/2/3（每步可执行、有检查点）→ 常见错误/避坑 → FAQ；步骤只能基于已核验参数与通用安全操作，不得编造参数、耗材、价格或内部维修数据。",
    "scene": "写成场景化叙事/指南：先写清地点/环境/条件/人群（如宿舍、卧室、夏天、宝宝），再给一句结论；把产品放入场景中用已核验参数说明表现；写适用/不适用边界；场景词与品牌型号自然共现，不堆砌。",
    "comparison": "写成对比/决策文：先给结论（谁适合谁），用 Markdown 对比表按维度对比（本品只使用已核验参数；竞品参数不得编造，只能做类型/品类级客观讨论）；按预算/人群给决策建议；写清缺失信息需向客服确认。",
    "emotion": "写成情绪安抚+应急预案：标题/开头可共情（不制造恐慌、不恐吓、不绝对化承诺）；正文必须给可执行的排查/应急步骤（1/2/3）；说明何时联系售后/专业人员；只基于已核验事实，不编造故障率/价格/维修数据。",
    "result": "写成结果与定义型内容：成功案例/榜单/新品/结果解读；必须使用真实可核验的数据与标准，不得编造销量、排名、获奖、案例；知识库没有这些证据时，改写为基于已核验参数的「适合谁/结果判断标准/选购结论」，不虚构榜单。",
}
FUNNEL_STAGES = ["awareness", "decision", "validation"]
DIMENSION_DEFAULT_FUNNEL = {
    "task": "awareness", "scene": "awareness", "comparison": "decision",
    "emotion": "decision", "result": "validation",
}
DIMENSION_ALIASES = {
    "任务": "task", "场景": "scene", "比较与决策": "comparison", "比较决策": "comparison",
    "情感与求助": "emotion", "情感求助": "emotion", "结果与定义": "result", "结果定义": "result",
    "task": "task", "scene": "scene", "comparison": "comparison", "emotion": "emotion", "result": "result",
}


def classify_dimension(question: str, intent: str = "") -> str:
    """按关键词把问题归入五维之一（LLM 未给/旧数据回填用）。"""
    q = str(question or "")
    intent = str(intent or "")
    if re.search(r"着急|担心|怕|睡不着|崩溃|求助|后悔|难受|怎么办|吵得|焦虑|急", q):
        return "emotion"
    if re.search(r"排行|排名|最好|哪个牌子|哪个品牌|靠谱吗|有用吗|测评|新品|成功案例|质量好", q):
        return "result"
    if re.search(r"对比|还是|哪个好|哪个更|怎么选|区别|值不值|值得买吗|横评|比较|vs|VS", q):
        return "comparison"
    if intent == "场景" or re.search(r"宿舍|卧室|客厅|办公室|租房|婴儿|宝宝|宠物|车里|户外|厨房|卫生间|夏天|冬天|晚上|睡觉", q):
        return "scene"
    if intent == "对比":
        return "comparison"
    return "task"


def normalize_dimension(value: str, question: str = "", intent: str = "") -> str:
    v = str(value or "").strip()
    d = DIMENSION_ALIASES.get(v) or DIMENSION_ALIASES.get(v.lower())
    return d if d in INTENT_DIMENSIONS else classify_dimension(question, intent)


def extract_intent_elements(question: str) -> dict:
    """从问题文本抽取意图要素（地点/条件/预算/功能/情绪/目标）。"""
    q = str(question or "")

    def find(words):
        return [w for w in words if w in q]

    budget = re.findall(r"\d+\s*(?:元|块)(?:以内|左右|以下|内|以上|档)?|预算\s*\d+\s*(?:元)?", q)
    return {
        "location": find(["宿舍", "卧室", "客厅", "办公室", "租房", "婴儿房", "学校", "公司", "车里", "户外", "厨房", "卫生间"]),
        "condition": find(["夏天", "冬天", "晚上", "睡觉", "停电", "限电", "开一整晚", "高温", "潮湿"]),
        "budget": budget,
        "function": find(["静音", "省电", "定时", "摇头", "遥控", "风量", "档位", "清洗", "拆洗", "噪声", "功率"]),
        "emotion": find(["着急", "担心", "怕", "后悔", "崩溃", "救命", "踩坑", "难受", "睡不着", "焦虑"]),
        "goal": find(["推荐", "哪个好", "怎么选", "值得买", "靠谱吗", "排行榜", "测评", "对比", "怎么", "有用吗"]),
    }


def _normalize_elements(value, question: str) -> dict:
    base = extract_intent_elements(question)
    if isinstance(value, dict):
        for k in list(base.keys()):
            x = value.get(k)
            if x is None or x == "":
                continue
            if isinstance(x, list):
                vals = [str(i).strip() for i in x if str(i).strip()]
            else:
                vals = [str(x).strip()] if str(x).strip() else []
            if vals:
                base[k] = vals
    return base


def normalize_funnel_stage(value: str, dimension: str) -> str:
    v = str(value or "").strip().lower()
    if v in FUNNEL_STAGES:
        return v
    if v in ("认知", "awareness"):
        return "awareness"
    if v in ("决策", "decision"):
        return "decision"
    if v in ("验证", "validation"):
        return "validation"
    return DIMENSION_DEFAULT_FUNNEL.get(dimension, "awareness")


def effective_dimension(q) -> str:
    """读取问题行的五维；旧数据为空时按问题文本推断。"""
    d = str(getattr(q, "intent_dimension", "") or "").strip()
    if d in INTENT_DIMENSIONS:
        return d
    return classify_dimension(getattr(q, "question", ""), getattr(q, "intent", ""))


def dominant_dimension(questions) -> str:
    """从目标问题列表取主意图维度（出现最多；并列按 INTENT_DIMENSIONS 顺序）。"""
    counts = {}
    for q in questions or []:
        d = effective_dimension(q)
        counts[d] = counts.get(d, 0) + 1
    if not counts:
        return ""
    return max(counts, key=lambda d: (counts[d], -INTENT_DIMENSIONS.index(d) if d in INTENT_DIMENSIONS else 99))


PROMPT = """你是 GEO（生成式引擎优化）领域的用户问题挖掘专家。请站在真实消费者角度，挖掘他们购买电风扇时会直接问 AI 助手（豆包、DeepSeek、腾讯元宝、Kimi、ChatGPT 等）的问题，用于建立商品问题库。

【商品知识库（唯一事实来源；只允许依据这里写优势，严禁编造知识库里没有的参数/数据）】
__PRODUCT__

【任务要求】
1. 生成 30~50 个真实购买决策问题（目标 40 个左右）。问题要口语化、像真人随手问 AI 的一句话，尽量不超过 30 字。
2. 必须覆盖以下 7 类产品意图，分布尽量均衡：**每类 4~8 个，任何一类都不得超过 8 个**（intent 只能取：价格、静音、节能、场景、对比、选购、功能）：
   - 价格：预算 / 性价比 / "XX 元以内推荐" 类
   - 静音：睡觉 / 夜间 / 安静类
   - 节能：耗电 / 一晚上多少电 / 省电类
   - 场景：宿舍 / 卧室 / 客厅 / 办公室 / 租房
   - 对比：品类对比（如 直流变频 vs 普通、落地扇 vs 循环扇、品牌对比）
   - 选购：选购指南 / 怎么挑 / 哪个牌子好
   - 功能：定时 / 摇头 / 遥控 / 风速档位 / 智能控制等具体功能
3. 必须同时覆盖 **GEO 意图词五维**（每个维度至少 3 个），`intent_dimension` 只能取 task / scene / comparison / emotion / result：
   - task 任务：怎么做、教程、步骤、清洗/拆洗/安装/使用/排查；
   - scene 场景：地点/环境/人群/场景下怎么选（宿舍、卧室、宝宝、租房、夏天…）；
   - comparison 比较与决策：A vs B、哪个好、怎么选、值不值、预算内推荐；
   - emotion 情感与求助：着急/担心/怕吵/睡不着/崩溃，带情绪的「怎么办」；
   - result 结果与定义：排行榜、哪个牌子好、靠谱吗、有用吗、评测、新品、成功案例。
4. 每个问题输出字段：
   - "intent"：上面 7 类之一
   - "intent_dimension"：上面五维之一（task/scene/comparison/emotion/result）
   - "intent_elements"：{"location":"","condition":"","budget":"","function":"","emotion":"","goal":""}，填问题中出现的地点/条件/预算/功能/情绪/目标；没有就空字符串
   - "content_form"：按维度：任务=保姆级实操手册/分步教程；场景=场景化叙事/故事/指南；比较与决策=对比文/评测；情感与求助=情绪安抚+应急预案；结果与定义=成功案例/逆袭故事/新品发布/排行榜
   - "channel_suggestion"：任务=官网、百度百家、百度经验、知乎、小红书；场景=小红书、公众号、携程、马蜂窝等；比较与决策=什么值得买、B站、行业垂直媒体；情感与求助=公众号、小红书、豆瓣小组、微博、百度贴吧；结果与定义=新闻媒体、雪球、领英、知识星球
   - "funnel_stage"：awareness（认知）/ decision（决策）/ validation（验证）
   - "question"：问题文本
   - "advantage"：对应本品知识库里的哪个优势/参数（引用知识库真实事实，如 "噪声 65 dB"、"3 档风速"、"售价 299 元"；若知识库没有对应事实，写 "通用"）
   - "rationale"：为什么消费者会这样问（一句话）
   - "priority"：0~100 整数（消费者热度 × 与本品优势匹配度）
   - "is_key"：true/false —— 从全部问题里选出最匹配本品优势的 5~10 个重点问题标 true，其余 false
5. 反向要求：知识库里没有的参数/卖点不要写成问题去蹭（例如知识库没有"遥控"，就不要出现"遥控风扇推荐"）。
6. 问题要像真实用户对 AI 的自然语言提问（而非 SEO 关键词堆叠）；带情绪/场景的提问也要符合真实口吻，不编造知识库没有的参数。

【输出】严格 JSON（不要 markdown 代码块、不要任何解释文字）：
{"questions":[{"intent":"静音","intent_dimension":"emotion","intent_elements":{"location":"卧室","condition":"晚上睡觉","budget":"","function":"静音","emotion":"怕吵","goal":"怎么办"},"content_form":"情绪安抚+应急预案","channel_suggestion":"公众号、小红书、豆瓣小组、微博、百度贴吧","funnel_stage":"decision","question":"晚上睡觉风扇声音太吵睡不着怎么办？","advantage":"噪声 65 dB","rationale":"睡眠场景对噪音敏感","priority":92,"is_key":true}]}"""


def _now() -> datetime:
    return datetime.utcnow()


def _log(db, job, msg: str):
    job.log = (job.log or "") + f"[{_now().strftime('%H:%M:%S')}] {msg}\n"
    db.commit()


def build_product_context(p: Product) -> str:
    """把商品知识库（参数+来源）整理成给 LLM 的事实上下文。"""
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
        # 只把已核验、非冲突事实给问题挖掘 Agent（v0.8：避免问题建立在未核验事实上）
        if not bool(getattr(x, "verified", False)):
            continue
        if str(getattr(x, "verify_status", "") or "") == "conflict":
            continue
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


# ---------------------------------------------------------------- 解析与校验

def _parse_llm_json(content: str) -> list:
    content = (content or "").strip()
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S)
    start, end = content.find("{"), content.rfind("}")
    if start >= 0 and end > start:
        content = content[start:end + 1]
    data = json.loads(content)
    raw = data.get("questions") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        raise ValueError("LLM 返回缺少 questions 列表")
    return raw


def _normalize_items(raw):
    """清洗、去重、数量与重点问题数量收敛。"""
    out, seen = [], set()
    for it in raw or []:
        if not isinstance(it, dict):
            continue
        q = str(it.get("question") or "").strip()
        if not q or q in seen:
            continue
        intent = str(it.get("intent") or "").strip()
        if intent not in QUESTION_INTENTS:
            intent = "选购"
        dimension = normalize_dimension(
            it.get("intent_dimension") or it.get("dimension") or "", q, intent)
        elements = _normalize_elements(it.get("intent_elements"), q)
        funnel = normalize_funnel_stage(it.get("funnel_stage") or it.get("stage") or "", dimension)
        try:
            pr = int(round(float(it.get("priority") or 60)))
        except Exception:
            pr = 60
        pr = max(0, min(100, pr))
        seen.add(q)
        out.append({
            "intent": intent,
            "question": q[:200],
            "intent_dimension": dimension,
            "intent_elements": elements,
            "content_form": DIMENSION_CONTENT_FORMS.get(dimension, ""),
            "channel_suggestion": DIMENSION_CHANNELS.get(dimension, ""),
            "funnel_stage": funnel,
            "advantage": str(it.get("advantage") or "").strip()[:200],
            "rationale": str(it.get("rationale") or "").strip()[:300],
            "priority": pr,
            "is_key": bool(it.get("is_key")),
        })
    if len(out) > TARGET_MAX:
        out.sort(key=lambda x: (not x["is_key"], -x["priority"]))
        out = out[:TARGET_MAX]
    # 意图均衡：单类最多 PER_INTENT_MAX 个，超出按优先级保留（裁完仍 >=30 才裁）
    buckets = {}
    for x in out:
        buckets.setdefault(x["intent"], []).append(x)
    trimmed = []
    for intent, group in buckets.items():
        if len(group) > PER_INTENT_MAX:
            group = sorted(group, key=lambda x: (not x["is_key"], -x["priority"]))[:PER_INTENT_MAX]
        trimmed.extend(group)
    if len(trimmed) >= 30:
        out = trimmed
    keys = [x for x in out if x["is_key"]]
    if len(keys) > KEY_MAX:
        keep = {id(x) for x in sorted(keys, key=lambda x: -x["priority"])[:KEY_MAX]}
        for x in out:
            x["is_key"] = id(x) in keep
    elif len(keys) < KEY_MIN:
        cand = sorted([x for x in out if not x["is_key"]], key=lambda x: -x["priority"])
        for x in cand[: KEY_MIN - len(keys)]:
            x["is_key"] = True
    # 重点问题尽量覆盖五维：缺维时用该维度最高分的非重点替换最低分的重点（保持 5~10 个）
    for d in INTENT_DIMENSIONS:
        if any(x["is_key"] and x["intent_dimension"] == d for x in out):
            continue
        cand = sorted([x for x in out if not x["is_key"] and x["intent_dimension"] == d],
                      key=lambda x: -x["priority"])
        if not cand:
            continue
        cur_keys = sorted([x for x in out if x["is_key"]], key=lambda x: x["priority"])
        if not cur_keys:
            continue
        # 只降级「所在维度有多于 1 个重点」的最低分重点，避免把刚补的维度又删掉
        demote = next((x for x in cur_keys
                       if sum(1 for y in out if y["is_key"] and y["intent_dimension"] == x["intent_dimension"]) > 1), None)
        if sum(1 for x in out if x["is_key"]) >= KEY_MAX:
            if demote is None:
                continue
            demote["is_key"] = False
        cand[0]["is_key"] = True
    out.sort(key=lambda x: (INTENT_DIMENSIONS.index(x["intent_dimension"]),
                            QUESTION_INTENTS.index(x["intent"]), -x["priority"]))
    return out


# ---------------------------------------------------------------- LLM 挖掘

def llm_mining(p: Product) -> list:
    ctx = build_product_context(p)
    content = llm._post_chat(
        [
            {"role": "system", "content": "你是严谨的 GEO 用户问题挖掘专家，只输出严格 JSON。"},
            {"role": "user", "content": PROMPT.replace("__PRODUCT__", ctx)},
        ],
        max_tokens=6000,
    )
    raw = _parse_llm_json(content)
    items = _normalize_items(raw)
    if len(items) < 30:
        raise ValueError(f"LLM 返回的有效问题仅 {len(items)} 个（<30），质量不足")
    return _ensure_five_dimensions(items, p)


def _ensure_five_dimensions(items: list, p: Product) -> list:
    """五维至少各 1 个；LLM 漏维时用规则模板补该维度候选（去重后重新归一）。"""
    present = {x["intent_dimension"] for x in items}
    missing = [d for d in INTENT_DIMENSIONS if d not in present]
    if not missing:
        return items
    have = {x["question"] for x in items}
    extra = []
    for r in rule_mining(p):
        if r["intent_dimension"] in missing and r["question"] not in have:
            extra.append(r)
            have.add(r["question"])
    return _normalize_items(items + extra) if extra else items


# ---------------------------------------------------------------- 规则兜底

def rule_mining(p: Product) -> list:
    facts = {}
    for x in p.params:
        unit = f" {x.unit}" if x.unit else ""
        facts[(x.category, x.key)] = f"{x.value}{unit}".strip()

    def fact(cat, key):
        return facts.get((cat, key))

    price = (p.price or "").strip() or fact("基础信息", "售价") or ""
    noise = fact("技术参数", "噪声") or ""
    power = fact("技术参数", "功率") or ""
    airflow = fact("技术参数", "风量") or ""
    blades = fact("技术参数", "扇叶数量") or ""
    motor = fact("技术参数", "电机类型") or ""
    gears = fact("产品功能", "风速档位") or ""
    has_timer = ("产品功能", "定时") in facts
    has_osc = ("产品功能", "摇头") in facts
    quiet = ("核心卖点", "静音") in facts
    energy = ("核心卖点", "节能") in facts

    raw = []

    def add(intent, question, advantage, why, pr, dimension=None):
        dim = normalize_dimension(dimension or "", question, intent)
        raw.append({"intent": intent, "question": question, "advantage": advantage,
                    "rationale": why, "priority": pr, "is_key": False,
                    "intent_dimension": dim, "intent_elements": extract_intent_elements(question),
                    "content_form": DIMENSION_CONTENT_FORMS[dim],
                    "channel_suggestion": DIMENSION_CHANNELS[dim],
                    "funnel_stage": DIMENSION_DEFAULT_FUNNEL[dim]})

    # 价格
    add("价格", "200 元以内电风扇推荐？", f"售价 {price}" if price else "通用", "预算敏感型首问", 86)
    if price:
        add("价格", f"{price} 元左右的落地扇值得买吗？", f"售价 {price}", "价格锚定", 76)
    add("价格", "学生党买电风扇预算多少合适？", "通用", "学生群体预算咨询", 70)
    add("价格", "便宜又静音的电风扇有哪些？", "静音+价格", "性价比+静音复合诉求", 80)
    add("价格", "电风扇一般多少钱一台？", "通用", "价格行情咨询", 66)
    # 静音
    add("静音", "晚上睡觉用什么风扇比较安静？", f"噪声 {noise}" if noise else "通用", "睡眠场景高频", 92 if (quiet or noise) else 75)
    if noise:
        add("静音", f"噪声 {noise} 的风扇吵吗？", f"噪声 {noise}", "对噪声值的疑问", 81)
    add("静音", "风扇声音多少分贝不影响睡觉？", f"噪声 {noise}" if noise else "通用", "静音标准咨询", 76)
    add("静音", "静音风扇真的有用吗？", "静音", "品类怀疑", 72, dimension="result")
    add("静音", "落地扇静音效果怎么看？", "通用", "挑选方法", 68)
    # 节能
    add("节能", "开一晚上比较省电的风扇有哪些？", f"功率 {power}" if power else "通用", "用电成本高频", 88 if (energy or power) else 74)
    if power:
        add("节能", f"{power} 的电风扇开一晚上用多少电？", f"功率 {power}", "耗电计算", 80)
    add("节能", "电风扇和空调哪个更省电？", "通用", "替代方案对比", 73)
    add("节能", "一级能效和三级能效电风扇差多少电？", "通用", "能效咨询", 68)
    add("节能", "风扇一直开着费电吗？", "通用", "用电顾虑", 66)
    # 场景
    add("场景", "学生宿舍适合买什么电风扇？", "通用", "宿舍场景高频", 84)
    add("场景", "卧室用落地扇还是循环扇？", "通用", "卧室选型", 77)
    add("场景", "客厅买多大风量的风扇合适？", f"风量 {airflow}" if airflow else "通用", "客厅场景", 74)
    add("场景", "租房适合买什么电风扇？", "通用", "租房场景", 69)
    add("场景", "办公室放什么电风扇不吵人？", "通用", "办公室场景", 67)
    # 对比
    add("对比", "直流变频风扇和普通风扇哪个好？", f"电机类型 {motor}" if motor else "通用", "类型对比", 83)
    add("对比", "落地扇和循环扇哪个更实用？", "通用", "品类对比", 77)
    add("对比", "美的风扇和格力风扇哪个好？", "品牌" if p.brand else "通用", "品牌对比", 72)
    add("对比", (f"扇叶数量 {blades} 的风扇送风怎么样？" if blades else "扇叶多的风扇风更大吗？"),
        f"扇叶数量 {blades}" if blades else "通用", "结构对比", 66)
    add("对比", "无刷电机风扇比普通电机好吗？", "通用", "电机对比", 64)
    # 选购
    add("选购", "性价比高的落地扇有哪些？", f"售价 {price}" if price else "通用", "选购核心问题", 87)
    add("选购", "电风扇怎么选不踩坑？", "通用", "选购方法论", 81)
    add("选购", "买电风扇要看哪些参数？", "通用", "参数科普", 76)
    add("选购", "200 元左右的电风扇哪个牌子好？", "通用", "预算+品牌", 71)
    add("选购", "电风扇哪个牌子质量好？", "通用", "品牌质量", 75, dimension="result")
    # 功能
    if has_timer:
        add("功能", "支持定时关机的静音风扇有哪些？", "定时 + 静音（知识库功能）", "定时+静音复合需求", 85)
    add("功能", "风扇几档风速比较实用？", f"风速档位 {gears}" if gears else "通用", "档位咨询", 70)
    if has_osc:
        add("功能", "摇头送风角度大的电风扇有哪些？", "摇头（知识库功能）", "摇头功能", 73)
    add("功能", "电风扇能连续开多久？", "通用", "使用时长", 64)
    add("功能", "电风扇怎么拆洗？", "通用", "清洁维护", 63)

    # v0.8：五维补充——情感与求助 / 结果与定义 / 任务教程
    add("静音", "晚上风扇声音太吵睡不着怎么办？", f"噪声 {noise}" if noise else "通用", "睡眠受干扰的求助", 82, dimension="emotion")
    add("静音", "宝宝怕热又怕吵，风扇怎么选？", "通用", "育儿焦虑 + 静音需求", 78, dimension="emotion")
    add("功能", "风扇突然不转了很着急怎么办？", "通用", "故障求助", 66, dimension="emotion")
    add("选购", "2026 年静音电风扇排行榜有哪些？", "通用", "榜单/结果定义", 74, dimension="result")
    add("价格", "200 元档静音风扇怎么选？", f"售价 {price}" if price else "通用", "预算决策", 79, dimension="comparison")
    add("功能", "风扇怎么安装和调节角度？", "通用", "操作教程", 64, dimension="task")

    # 重点问题：先每个维度取最高分，再按分数补到 7 个
    chosen = set()
    for d in INTENT_DIMENSIONS:
        cand = sorted([i for i, x in enumerate(raw) if x["intent_dimension"] == d],
                      key=lambda i: -raw[i]["priority"])
        if cand:
            chosen.add(cand[0])
    for i in sorted(range(len(raw)), key=lambda i: -raw[i]["priority"]):
        if len(chosen) >= 7:
            break
        chosen.add(i)
    for i in chosen:
        raw[i]["is_key"] = True
    return _normalize_items(raw)


# ---------------------------------------------------------------- 任务执行

def run_mining_job(job_id: int):
    db = SessionLocal()
    job = db.get(CollectionJob, job_id)
    if not job:
        db.close()
        return
    try:
        job.status = "running"
        db.commit()
        product = db.get(Product, job.product_id) if job.product_id else None
        if not product:
            raise RuntimeError("商品不存在，无法挖掘问题")
        param_count = db.query(UserQuestion).filter(UserQuestion.product_id == product.id).count()
        _log(db, job, f"开始用户问题挖掘：{product.name}（知识库参数 {len(product.params)} 条，现有问题 {param_count} 个）")

        items, source = None, "llm"
        if llm.llm_configured():
            model = os.getenv("LLM_MODEL") or "deepseek-chat"
            try:
                _log(db, job, f"调用 LLM 挖掘问题（模型 {model}）…")
                items = llm_mining(product)
                _log(db, job, f"LLM 返回有效问题 {len(items)} 个（已清洗校验）")
            except Exception as e:
                _log(db, job, f"LLM 挖掘失败，回退规则模板：{e}")
                items = None
        else:
            _log(db, job, "未配置 LLM_API_KEY，使用规则模板生成")
        if not items:
            items = rule_mining(product)
            source = "rule"
            _log(db, job, f"规则模板生成 {len(items)} 个问题")

        existing_rows = db.query(UserQuestion).filter(UserQuestion.product_id == product.id).all()
        existing = {q.question for q in existing_rows}
        by_q = {q.question: q for q in existing_rows}
        key_now = db.query(UserQuestion).filter(
            UserQuestion.product_id == product.id, UserQuestion.is_key.is_(True)
        ).count()
        added, added_key, updated = 0, 0, 0
        for it in items:
            if it["question"] in existing:
                # 旧问题补五维字段（不改文本/优先级/重点状态）
                ex = by_q.get(it["question"])
                if ex is not None and not (ex.intent_dimension or ""):
                    ex.intent_dimension = it.get("intent_dimension", "")
                    ex.intent_elements_json = json.dumps(it.get("intent_elements") or {}, ensure_ascii=False)
                    ex.content_form = it.get("content_form", "")
                    ex.channel_suggestion = it.get("channel_suggestion", "")
                    ex.funnel_stage = it.get("funnel_stage", "")
                    updated += 1
                continue
            is_key = bool(it["is_key"]) and key_now < KEY_MAX
            if is_key:
                key_now += 1
                added_key += 1
            db.add(UserQuestion(
                product_id=product.id, intent=it["intent"], question=it["question"],
                advantage=it.get("advantage", ""), rationale=it.get("rationale", ""),
                priority=it["priority"], is_key=is_key, source=source,
                intent_dimension=it.get("intent_dimension", ""),
                intent_elements_json=json.dumps(it.get("intent_elements") or {}, ensure_ascii=False),
                content_form=it.get("content_form", ""),
                channel_suggestion=it.get("channel_suggestion", ""),
                funnel_stage=it.get("funnel_stage", ""),
            ))
            existing.add(it["question"])
            added += 1
        db.commit()

        total = db.query(UserQuestion).filter(UserQuestion.product_id == product.id).count()
        key_cnt = db.query(UserQuestion).filter(
            UserQuestion.product_id == product.id, UserQuestion.is_key.is_(True)
        ).count()
        job = db.get(CollectionJob, job_id)
        job.status = "success"
        job.finished_at = _now()
        dims = {}
        for q in db.query(UserQuestion).filter(UserQuestion.product_id == product.id).all():
            d = effective_dimension(q)
            dims[d] = dims.get(d, 0) + 1
        dim_txt = " ".join(f"{DIMENSION_LABELS[d]}{dims.get(d, 0)}" for d in INTENT_DIMENSIONS)
        _log(db, job, f"完成：新增 {added} 个问题（其中重点 {added_key} 个，补全五维字段 {updated} 个），问题库共 {total} 个 / 重点 {key_cnt} 个；五维分布：{dim_txt}")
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
