# -*- coding: utf-8 -*-
"""规则提取器（电风扇领域，v0.7）：无 LLM 时按关键词/正则提取。

v0.7 修复：
- 功能否定语义（「不支持遥控」→ 遥控=不支持，不再误提为「支持」）；
- 售价与电费/优惠/原价区分；
- 风速总档位与测试档位区分（「1档噪声26.6dB，共12档」→ 总档位 12 档）；
- 同一参数多测试条件并存（低档噪声26dB / 高档噪声55dB → 两条）；
- 每条参数保留原始单位 raw_unit、测试条件、数据来源、原文证据 evidence_quote。
原则：只提取文本中明确出现的信息；测试条件只在原文出现相关表述时填写，否则留空，绝不编造。
"""
import re

BRANDS = [
    "美的", "Midea", "格力", "Gree", "小米", "米家", "艾美特", "Airmate", "奥克斯", "AUX",
    "先锋", "志高", "澳柯玛", "海尔", "戴森", "Dyson", "荣事达", "康佳", "长虹", "苏泊尔",
    "松下", "飞利浦", "东芝", "西屋", "华生", "钻石牌",
]

FEATURES = [("摇头", r"摇头"), ("定时", r"定时"), ("遥控", r"遥控"),
            ("智能控制", r"(?:智能控制|智能|APP|手机控制|WiFi|Wi-Fi|语音控制)")]
SELLING_POINTS = [("静音", r"静音|低噪"), ("节能", r"节能|省电|一级能效"), ("大风量", r"大风量|强风|风量大"),
                  ("易拆洗", r"易拆洗|可拆洗|拆洗"), ("便携", r"便携|轻便|折叠|台地两用")]
SCENES = ["卧室", "客厅", "宿舍", "办公室"]

UNIT_ALIASES = {
    "立方米/分钟": "m³/min", "m3/min": "m³/min", "m³/min": "m³/min", "m³/分钟": "m³/min",
    "m³/h": "m³/h", "m3/h": "m³/h", "CFM": "CFM",
    "分贝": "dB", "瓦": "W", "瓦特": "W", "毫米": "mm", "厘米": "cm",
    "公斤": "kg", "千克": "kg", "挡": "档",
}

NEG_PREFIX = ("不支持", "不具备", "不带", "不含", "不配", "没有", "无", "不能", "无法",
              "未配备", "未配", "未搭载", "未内置", "非")
NEG_SUFFIX_RE = re.compile(r"^[\s）)】\]：:为是]*(?:不支持|不具备|不具备|无|没有|否|×|✗|不可|不能)")
PRICE_EXCLUDE_RE = re.compile(
    r"电费|电价|耗电|度电|用电|一晚|每晚|一晚|一年|夏天|冬天|每天|每月|每小时|折算|"
    r"优惠|立减|满减|券|返现|补贴|省下|节省|省了|便宜了|便宜|原价|划线价|指导价|建议零售价|"
    r"月费|运费|押金|定金|利息|分期"
)
PRICE_STRONG_RE = re.compile(
    r"(到手价|活动价|券后价|促销价|秒杀价|囤货价|现价|一口价|自营价|售价|价格|官方价|参考价|定价|京东价|天猫价|报价)"
    r"\s*(?:为|是|仅|低至|约|[:：])?\s*[¥￥]?\s*(\d+(?:\.\d+)?(?:\s*[-~～—]\s*\d+(?:\.\d+)?)?)\s*元?"
)
PRICE_HIGH_LABELS = ("到手价", "活动价", "券后价", "促销价", "秒杀价", "囤货价", "现价", "一口价", "自营价")
CURRENCY_RE = re.compile(r"[¥￥]\s*(\d+(?:\.\d+)?(?:\s*[-~～—]\s*\d+(?:\.\d+)?)?)")
BARE_YUAN_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?(?:\s*[-~～—]\s*\d+(?:\.\d+)?)?)\s*元(?!\s*[/每])")

GEAR_COND_RE = re.compile(
    r"(?:第?\s*[一二两三四五六七八九十\d]{1,3}\s*[档挡](?:位)?|"
    r"[低中高]档(?:位)?|最大档|最小档|最高档|最低档|睡眠档|静音档|强档|弱档|柔风档|自然风档?)"
)
DIST_COND_RE = re.compile(
    r"(?:距(?:离)?[^0-9，。；\n]{0,6}\d+(?:\.\d+)?\s*(?:米|m)|"
    r"\d+(?:\.\d+)?\s*(?:米|m)\s*(?:处|距离|以内|外)?)"
)
TOTAL_GEAR_PREFIX = ("共", "总共", "一共", "总计", "合计")


def _snippet(text: str, start: int, end: int, pad: int = 20) -> str:
    s = max(0, start - pad)
    e = min(len(text), end + pad)
    return re.sub(r"\s+", " ", text[s:e]).strip()


def _sentence_span(text: str, start: int, end: int):
    """取匹配所在句子（。！？换行；;为界）的区间，避免跨句误抓条件/档位。"""
    left = 0
    for sep in ("。", "！", "？", "\n", "；", ";"):
        i = text.rfind(sep, 0, start)
        left = max(left, i + 1)
    right = len(text)
    for sep in ("。", "！", "？", "\n", "；", ";"):
        j = text.find(sep, end)
        if j != -1:
            right = min(right, j)
    return left, right


def _norm_condition_str(tokens) -> str:
    out = []
    for t in tokens:
        t = re.sub(r"\s+", "", t or "").replace("挡", "档")
        if not t:
            continue
        # 中文数字归一化（一档 → 1档 等常用情形）
        t = re.sub(r"第?([一二两三四五六七八九十])档位?", lambda m: {
            "一": "1", "二": "2", "两": "2", "三": "3", "四": "4", "五": "5",
            "六": "6", "七": "7", "八": "8", "九": "9", "十": "10",
        }.get(m.group(1), m.group(1)) + "档", t)
        if t not in out:
            out.append(t)
    return "；".join(out)


def _find_test_cond(text: str, m) -> str:
    """只在匹配值同一句子的紧邻上下文中找测试条件（档位 / 距离 / 工况），避免跨句误挂。"""
    l, r = _sentence_span(text, m.start(), m.end())
    # 再按逗号/顿号切到当前小句，避免把「低档噪声26dB，高档噪声55dB」的两个条件都挂到第一条上
    left_cut = max(text.rfind(ch, l, m.start()) for ch in "，,、")
    right_cuts = [i for i in (text.find(ch, m.end(), r) for ch in "，,、") if i != -1]
    seg_left = text[max(l, left_cut + 1, m.start() - 30): m.start()]
    seg_right = text[m.end(): min(r, min(right_cuts) if right_cuts else r, m.end() + 30)]
    # 值后面紧跟括号内的完整测试条件（如「（1档，距风扇1米处测量）」）：括号内不按逗号截断
    paren = ""
    mp = re.match(r"\s*[（(]([^）)]{0,50})[）)]", text[m.end(): min(len(text), m.end() + 60)])
    if mp:
        paren = mp.group(1)
    seg = seg_left + " " + seg_right + " " + paren
    tokens = []
    for gm in GEAR_COND_RE.finditer(seg):
        prev = seg[max(0, gm.start() - 3): gm.start()]
        if any(p in prev for p in TOTAL_GEAR_PREFIX):
            continue
        tokens.append(gm.group(0))
    # 排除量词距离误匹配（如 "1米" 中的条件确实需要）
    for dm in DIST_COND_RE.finditer(seg):
        tokens.append(dm.group(0))
    # 其他工况词（环境/标准/测试）
    for om in re.finditer(r"(?:标准工况|测试工况|实验室环境|环境下|条件下|静音档位|睡眠模式)", seg):
        tokens.append(om.group(0))
    return _norm_condition_str(tokens)


def _feature_state(text: str, pattern: str):
    """返回 (状态, 证据 match)：'支持' / '不支持' / None。
    存在肯定出现优先；只有否定出现时返回「不支持」并保留原文。
    """
    pos, neg = [], []
    for m in re.finditer(pattern, text or "", flags=re.IGNORECASE):
        s, e = m.start(), m.end()
        l, _ = _sentence_span(text, s, e)
        prefix = text[max(l, s - 16):s]
        suffix = text[e:e + 10]
        negated = any(w in prefix for w in NEG_PREFIX) or bool(NEG_SUFFIX_RE.match(suffix))
        # 「无需遥控」「不用遥控」等也属否定
        if any(w in prefix for w in ("无需", "不用", "不需要", "不支持", "没有")):
            negated = True
        if negated:
            neg.append(m)
        else:
            pos.append(m)
    if pos:
        return "支持", pos[0]
    if neg:
        return "不支持", neg[0]
    return None, None


def _add(params, category, key, value, unit, evidence, test_conditions="",
         raw_unit="", source_url="", method="rule"):
    if value in (None, ""):
        return
    params.append({
        "category": category, "key": key, "value": str(value).strip(),
        "unit": unit, "raw_unit": raw_unit or unit,
        "source": f"原文摘录：{evidence}" if evidence else "",
        "source_url": source_url or "",
        "evidence_quote": evidence or "",
        "test_conditions": test_conditions or "",
        "extract_method": method,
    })


def _first(text, patterns):
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            return m
    return None


# ---------------------------------------------------------------- 售价（区分电费 / 优惠 / 原价）

def extract_price(text: str):
    """返回 (价格文本, 证据, 原始单位) 或 None。

    - 高价标签（到手价/活动价/券后价/现价…）> 常规价签（售价/价格/官方价…）> 货币符号 > 裸「元」；
    - 电费 / 优惠 / 原价 / 运费等上下文一律不计入售价。
    """
    cands = []
    for m in PRICE_STRONG_RE.finditer(text or ""):
        label = m.group(1)
        start = m.start(1)
        # 排除「原价 / 划线价」被「价格」误命中（标签文本本身已限定 price labels，不匹配「原价」）
        prefix = text[max(0, start - 8):start]
        if any(w in prefix for w in ("优惠", "立减", "券", "返", "省")) and label in ("价格", "售价"):
            continue
        prio = 4 if label in PRICE_HIGH_LABELS else 3
        cands.append((prio, start, m.group(2).replace(" ", ""), _snippet(text, m.start(), m.end())))
    for m in CURRENCY_RE.finditer(text or ""):
        prefix = text[max(0, m.start() - 8):m.start()]
        if PRICE_EXCLUDE_RE.search(prefix):
            continue
        cands.append((3, m.start(), m.group(1).replace(" ", ""), _snippet(text, m.start(), m.end())))
    for m in BARE_YUAN_RE.finditer(text or ""):
        l, _ = _sentence_span(text, m.start(), m.end())
        ctx = text[max(l, m.start() - 14): min(len(text), m.end() + 8)]
        if PRICE_EXCLUDE_RE.search(ctx):
            continue
        cands.append((1, m.start(), m.group(1).replace(" ", ""), _snippet(text, m.start(), m.end())))
    if not cands:
        return None
    # 优先级最高 → 同等优先级取最先出现
    cands.sort(key=lambda x: (-x[0], x[1]))
    prio, _, val, ev = cands[0]
    return val, ev, "元"


# ---------------------------------------------------------------- 风速总档位（区分测试档位）

def extract_gear_total(text: str):
    """只提取「总档位」（共12档 / 12档可调 / 风速档位：12档…），不把「1档噪声」当总档位。"""
    strong_patterns = [
        r"(?:共|总共|一共|总计|合计)\s*(\d{1,2})\s*[档挡]",
        r"(\d{1,2})\s*[档挡]\s*(?:风速|风力)?\s*(?:可调|调节|可选|变速|可切换)",
        r"(?:风速档位|风速挡位|档位数|档位数量|风力档位)\s*(?:[（(][^）)]{0,8}[）)])?\s*[:：为共是]?\s*(\d{1,2})\s*[档挡]?",
        r"(?:风速|风力)\s*[:：为共]?\s*(\d{1,2})\s*[档挡]",
        r"[（(]\s*(\d{1,2})\s*[档挡]\s*[）)]",
        r"(\d{1,2})\s*[档挡]\s*(?:风速|风力)",
    ]
    for pat in strong_patterns:
        m = re.search(pat, text or "")
        if m:
            return m.group(1), _snippet(text, m.start(), m.end())
    # 兜底：裸「N档」但排除测试档位语境（附近有 噪声/dB/实测 或 第1档）
    for m in re.finditer(r"(\d{1,2})\s*[档挡]", text or ""):
        l, r = _sentence_span(text, m.start(), m.end())
        seg = text[max(l, m.start() - 10): min(r, m.end() + 10)]
        if re.search(r"噪声|噪音|dB|分贝|声压|实测|测试|测得", seg, flags=re.I):
            continue
        if "第" in text[max(0, m.start() - 2):m.start()]:
            continue
        return m.group(1), _snippet(text, m.start(), m.end())
    return None


# ---------------------------------------------------------------- 噪声（多测试条件并存）

def extract_noise(text: str) -> list:
    out = []
    seen = set()
    base_re = re.compile(r"(?:噪声|噪音|声压)\s*(?:值)?\s*[:：为约]?\s*(\d+(?:\.\d+)?)\s*(dB|分贝)(?:\s*\(A\))?", re.I)
    spans = []
    for m in base_re.finditer(text or ""):
        spans.append((m.start(), m.end()))
        cond = _find_test_cond(text, m)
        sig = (cond, m.group(1))
        if sig in seen:
            continue
        seen.add(sig)
        out.append({
            "value": m.group(1), "raw_unit": m.group(2), "unit": "dB",
            "test_conditions": cond,
            "evidence": _snippet(text, m.start(), m.end()),
            "start": m.start(),
        })
    # 同一句里后续省略「噪声」二字的 dB 值（如「低档噪声26dB，高档55dB」）
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(dB|分贝)", text or "", flags=re.I):
        if any(a <= m.start() < b for a, b in spans):
            continue
        l, r = _sentence_span(text, m.start(), m.end())
        seg_before = text[max(l, m.start() - 18): m.start()]
        gm = None
        for g in GEAR_COND_RE.finditer(seg_before):
            gm = g
        if not gm:
            continue
        cond = _norm_condition_str([gm.group(0)])
        sig = (cond, m.group(1))
        if sig in seen:
            continue
        seen.add(sig)
        out.append({
            "value": m.group(1), "raw_unit": m.group(2), "unit": "dB",
            "test_conditions": cond,
            "evidence": _snippet(text, m.start(), m.end()),
            "start": m.start(),
        })
    out.sort(key=lambda x: x["start"])
    return out


def extract(text: str) -> dict:
    text = text or ""
    params = []
    product = {}

    # 名称：取第一行「不像 键：值」的有意义文本，去掉「产品规格/规格书」等页面标题后缀
    lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 6]
    first_line = next((ln for ln in lines if "：" not in ln and ":" not in ln), "")
    if first_line:
        clean = re.sub(r"^【[^】]{1,40}】\s*", "", first_line).strip() or first_line
        clean = re.sub(r"\s*(?:产品规格|规格书|商品规格|产品参数|参数表|商品详情|产品介绍)\s*$", "", clean).strip()
        clean = re.sub(r"\s*[-_–—][^-_–—]{1,14}(?:商城|官网|旗舰店|京东|天猫|淘宝|苏宁)\s*$", "", clean).strip()
        product["name"] = re.sub(r"\s+", " ", clean or first_line)[:80]

    # 品牌
    for b in BRANDS:
        m = re.search(re.escape(b), text)
        if m:
            product["brand"] = b
            _add(params, "基础信息", "品牌", b, "", f"原文摘录：{_snippet(text, m.start(), m.end())}".replace("原文摘录：", ""))
            break

    # 型号
    m = _first(text, [r"型号[：:\s]*([A-Za-z0-9][A-Za-z0-9\-_+/\.]{1,24})"])
    if m:
        product["model"] = m.group(1)
        _add(params, "基础信息", "型号", m.group(1), "", _snippet(text, m.start(), m.end()))

    # 售价（修复：电费 / 优惠 / 原价不误认）
    pr = extract_price(text)
    if pr:
        price_val, price_ev, price_unit = pr
        product["price"] = price_val
        _add(params, "基础信息", "售价", price_val, price_unit, price_ev, raw_unit=price_unit)

    # 上市时间
    m = _first(text, [r"(?:上市时间|上市日期|发布时间|上市年份)[：:\s]*((?:19|20)\d{2}\s*[年\-/.]\s*\d{1,2}\s*月?)"])
    if m:
        v = re.sub(r"\s+", "", m.group(1))
        v = re.sub(r"[年月]", "-", v).strip("-")
        product["release_date"] = v
        _add(params, "基础信息", "上市时间", v, "", _snippet(text, m.start(), m.end()))

    # 功率
    m = _first(text, [r"(?:额定功率|电机功率|输入功率|功率)[^0-9\n]{0,8}(\d+(?:\.\d+)?)\s*(W|瓦)(?![hH])"])
    if m:
        _add(params, "技术参数", "功率", m.group(1), "W", _snippet(text, m.start(), m.end()),
             _find_test_cond(text, m), raw_unit=m.group(2))

    # 噪声（可能多条：低档 / 高档 / 1档 …）
    for nz in extract_noise(text):
        _add(params, "技术参数", "噪声", nz["value"], "dB", nz["evidence"],
             nz["test_conditions"], raw_unit=nz["raw_unit"])

    # 风量
    m = _first(text, [r"(?:风量|送风量)[^0-9\n]{0,10}(\d+(?:\.\d+)?)\s*(m³/min|m3/min|立方米/分钟|m³/分钟|m³/h|m3/h|CFM)"])
    if m:
        _add(params, "技术参数", "风量", m.group(1), UNIT_ALIASES.get(m.group(2), m.group(2)),
             _snippet(text, m.start(), m.end()), _find_test_cond(text, m), raw_unit=m.group(2))

    # 尺寸
    m = _first(text, [r"(?:尺寸|机身尺寸|整机尺寸|产品尺寸)[^0-9\n]{0,10}(\d{2,4}(?:\.\d+)?)\s*(?:mm|毫米)?\s*[×xX\*]\s*(\d{2,4}(?:\.\d+)?)\s*(?:mm|毫米)?\s*[×xX\*]\s*(\d{2,4}(?:\.\d+)?)"])
    if m:
        raw_unit = "mm" if re.search(r"mm|毫米", text[m.start():m.end() + 4]) else ""
        _add(params, "技术参数", "尺寸", f"{m.group(1)}×{m.group(2)}×{m.group(3)}", "mm",
             _snippet(text, m.start(), m.end()), _find_test_cond(text, m), raw_unit=raw_unit or "mm")

    # 重量
    m = _first(text, [r"(?:净重|产品重量|整机重量|重量)[^0-9\n]{0,8}(\d+(?:\.\d+)?)\s*(kg|KG|公斤|千克)"])
    if m:
        _add(params, "技术参数", "重量", m.group(1), "kg", _snippet(text, m.start(), m.end()),
             _find_test_cond(text, m), raw_unit=m.group(2))

    # 扇叶数量
    m = _first(text, [r"(\d{1,2})\s*片\s*(?:扇叶|风叶|叶)", r"(?:扇叶|风叶)(?:数量)?[^0-9\n]{0,4}(\d{1,2})\s*片?"])
    if m:
        val = m.group(1) or m.group(2)
        _add(params, "技术参数", "扇叶数量", val, "片", _snippet(text, m.start(), m.end()), raw_unit="片")

    # 电机类型
    m = _first(text, [r"(直流变频电机|直流无刷电机|无刷直流电机|无刷电机|直流电机|交流电机|变频电机|DC电机|BLDC)"])
    if m:
        val = "无刷直流电机" if m.group(1) == "BLDC" else m.group(1)
        _add(params, "技术参数", "电机类型", val, "", _snippet(text, m.start(), m.end()))

    # 风速档位（总档位，不取测试档位）
    gt = extract_gear_total(text)
    if gt:
        _add(params, "产品功能", "风速档位", f"{gt[0]}档", "", gt[1], raw_unit="档")

    # 产品功能（否定语义感知：不支持遥控 → 遥控=不支持）
    for key, pat in FEATURES:
        state, m = _feature_state(text, pat)
        if state and m:
            _add(params, "产品功能", key, state, "", _snippet(text, m.start(), m.end()), raw_unit="")

    # 核心卖点（被否定的不提取）
    for key, pat in SELLING_POINTS:
        state, m = _feature_state(text, pat)
        if state == "支持" and m:
            _add(params, "核心卖点", key, "主打", "", _snippet(text, m.start(), m.end()))

    # 适用场景（被否定的不提取）
    for scene in SCENES:
        st, m = _feature_state(text, scene)
        if st == "支持" and m:
            _add(params, "适用场景", scene, "适用", "", _snippet(text, m.start(), m.end()))

    # ---- 参数表型排版补充（如官网规格表：'额定功率（W）' 换行 '50'、'长452x宽400x高1350'）----
    def _has(key):
        return any(p["key"] == key for p in params)

    if not _has("功率"):
        m = re.search(r"(?:额定功率|输入功率|电机功率|功率)\s*[（(]\s*([Ww瓦]?)\s*[）)]\s*[:：]?\s*(\d+(?:\.\d+)?)", text)
        if m:
            _add(params, "技术参数", "功率", m.group(2), "W", _snippet(text, m.start(), m.end()),
                 raw_unit=m.group(1) or "W")

    if not _has("噪声"):
        m = re.search(r"(?:最大)?噪[声音]值?\s*[（(]\s*(dB|分贝)?\s*[）)]\s*[:：]?\s*(\d+(?:\.\d+)?)", text)
        if m:
            _add(params, "技术参数", "噪声", m.group(2), "dB", _snippet(text, m.start(), m.end()),
                 raw_unit=m.group(1) or "dB")

    if not _has("风量"):
        m = re.search(r"风量\s*[（(]\s*(m3/min|m³/min|立方米/分钟|m³/h|m3/h|CFM)\s*[）)]\s*[:：]?\s*(\d+(?:\.\d+)?)", text)
        if m:
            _add(params, "技术参数", "风量", m.group(2), UNIT_ALIASES.get(m.group(1), m.group(1)),
                 _snippet(text, m.start(), m.end()), raw_unit=m.group(1))

    if not _has("尺寸"):
        m = re.search(r"长\s*(\d{2,4}(?:\.\d+)?)\s*(?:mm|毫米)?\s*[xX×\*]\s*宽\s*(\d{2,4}(?:\.\d+)?)\s*(?:mm|毫米)?\s*[xX×\*]\s*高\s*(\d{2,4}(?:\.\d+)?)", text)
        if m:
            _add(params, "技术参数", "尺寸", f"{m.group(1)}×{m.group(2)}×{m.group(3)}", "mm",
                 _snippet(text, m.start(), m.end()), raw_unit="mm")

    if not _has("重量"):
        m = re.search(r"(?:净重|重量)\s*[（(]\s*(kg|KG|公斤|g|G)?\s*[）)]\s*[:：]?\s*(\d+(?:\.\d+)?)", text)
        if m:
            unit_raw = m.group(1) or "kg"
            unit_norm = "kg" if unit_raw.lower() in ("kg", "公斤") else unit_raw
            _add(params, "技术参数", "重量", m.group(2), unit_norm, _snippet(text, m.start(), m.end()),
                 raw_unit=unit_raw)

    if not _has("扇叶数量"):
        m = re.search(r"(?:扇叶片数|扇叶数量|叶片数|扇叶数)\s*(?:[（(]\s*片?\s*[）)])?\s*[:：]?\s*(\d{1,2})", text)
        if m:
            _add(params, "技术参数", "扇叶数量", m.group(1), "片", _snippet(text, m.start(), m.end()), raw_unit="片")

    if not _has("风速档位"):
        m = re.search(r"(?:档位数|风速档位|档位)\s*[（(]\s*档?\s*[）)]\s*[:：]?\s*(\d{1,2})", text)
        if m:
            _add(params, "产品功能", "风速档位", f"{m.group(1)}档", "", _snippet(text, m.start(), m.end()), raw_unit="档")

    return {"product": product, "params": params}
