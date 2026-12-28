# -*- coding: utf-8 -*-
"""结构化事实工具库（v0.7）：单位归一 / 数值事实解析 / 测试条件归一 / 声明抽取。

供 content_writer.validate_article（结构化事实核验）与 ai_analyzer（商品参数准确率）共用。
设计原则：
- 任何数字都必须带单位、并绑定到「型号 + 参数名 + 数值 + 单位 + 测试条件 + 证据来源」；
- 同类单位可换算（mm/cm、W/kW、m³/min↔m³/h 等），不同物理量绝不互相顶替（15W ≠ 15dB）；
- 测试条件（如 1 档 / 低档 / 高档）参与匹配，条件不同的同参数不混淆。
"""
import re

# ---------------------------------------------------------------- 单位

UNIT_ALIASES = {
    "w": "W", "瓦": "W", "瓦特": "W", "kw": "kW",
    "db": "dB", "分贝": "dB", "db(a)": "dB", "db（a）": "dB",
    "kg": "kg", "公斤": "kg", "千克": "kg", "g": "g", "克": "g",
    "mm": "mm", "毫米": "mm", "cm": "cm", "厘米": "cm", "m": "m", "米": "m",
    "m3/min": "m³/min", "m³/min": "m³/min", "立方米/分钟": "m³/min", "m³/分钟": "m³/min",
    "m3/h": "m³/h", "m³/h": "m³/h", "立方米/小时": "m³/h", "m³/小时": "m³/h",
    "cfm": "CFM",
    "档": "档", "挡": "档",
    "片": "片",
    "元": "元", "块": "元", "块钱": "元",
    "小时": "小时", "h": "小时",
    "rpm": "rpm", "转/分": "rpm", "r/min": "rpm",
    "度": "度",
}

# canonical unit -> (family, factor_to_base)
UNIT_BASE = {
    "W": ("power", 1.0), "kW": ("power", 1000.0),
    "dB": ("noise", 1.0),
    "kg": ("mass", 1.0), "g": ("mass", 0.001),
    "mm": ("length", 1.0), "cm": ("length", 10.0), "m": ("length", 1000.0),
    "m³/min": ("airflow", 1.0), "m³/h": ("airflow", 1.0 / 60.0), "CFM": ("airflow", 0.0283168),
    "档": ("gear", 1.0),
    "片": ("blade", 1.0),
    "元": ("price", 1.0),
    "小时": ("time", 1.0),
    "rpm": ("rpm", 1.0),
    "度": ("energy", 1.0),
}


def normalize_unit(unit: str) -> str:
    s = str(unit or "").strip().replace(" ", "")
    if not s:
        return ""
    key = s.lower()
    return UNIT_ALIASES.get(key, s)


def to_base(num: float, unit: str):
    """返回 (family, base_value)；无法归一则 (None, None)。"""
    u = normalize_unit(unit)
    if u not in UNIT_BASE:
        return None, None
    fam, factor = UNIT_BASE[u]
    return fam, float(num) * factor


def _clean_num_text(s: str) -> str:
    return str(s or "").strip()


def _num_float(s: str):
    try:
        return float(s)
    except Exception:
        return None


def _detect_trailing_unit(value: str, unit: str):
    """value 自带单位（如 '12档' / '50W' / '26.6dB'）而 unit 为空时识别。"""
    v = str(value or "").strip()
    if unit:
        return unit, v
    # 常见单位后缀（长单位优先）
    for suffix, canon in [
        ("m³/min", "m³/min"), ("m3/min", "m³/min"), ("立方米/分钟", "m³/min"),
        ("m³/h", "m³/h"), ("m3/h", "m³/h"), ("CFM", "CFM"),
        ("dB", "dB"), ("分贝", "dB"), ("kW", "kW"), ("W", "W"), ("瓦", "W"),
        ("kg", "kg"), ("公斤", "kg"), ("千克", "kg"),
        ("mm", "mm"), ("毫米", "mm"), ("cm", "cm"), ("厘米", "cm"),
        ("档", "档"), ("挡", "档"), ("片", "片"), ("元", "元"), ("小时", "小时"),
        ("rpm", "rpm"),
    ]:
        if v.endswith(suffix):
            return canon, v[: -len(suffix)].strip()
    return "", v


def extract_fact_numbers(value: str, unit: str = "") -> list:
    """把参数值解析成数值事实列表。

    返回 [{num, num_text, unit, family, base, numbers:[...], bases:[...], is_range}]
    - 支持单值、范围（199-299 元）、多值（1/2/4/8 小时）、三维尺寸（240×240×330 mm）。
    - 非数值文本（支持 / 不支持 / 直流无刷电机）返回 []。
    """
    raw_value = str(value or "").strip()
    if not raw_value:
        return []
    norm_unit = normalize_unit(unit)
    u, val = _detect_trailing_unit(raw_value, unit)
    u = normalize_unit(u)
    body = val.strip()
    # 去掉首尾装饰
    body = body.strip(" ，,；;")
    # 范围：199-299 / 199~299 / 199—299（负号不是范围）
    m_range = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:-|~|～|—|–|至|到)\s*(\d+(?:\.\d+)?)\s*[^\d]*", body)
    if m_range:
        n1, n2 = _num_float(m_range.group(1)), _num_float(m_range.group(2))
        if n1 is not None and n2 is not None:
            fam, b1 = to_base(n1, u)
            _, b2 = to_base(n2, u)
            return [{
                "num": n1, "num_text": m_range.group(1), "num2": n2, "num2_text": m_range.group(2),
                "unit": u, "family": fam, "base": b1, "base2": b2,
                "numbers": [n1, n2], "bases": [b1, b2], "is_range": True,
            }]
    # 多值：1/2/4/8 小时
    if re.fullmatch(r"\d+(?:\.\d+)?(?:\s*[/、,，]\s*\d+(?:\.\d+)?)+", body):
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", body)]
        fam = to_base(nums[0], u)[0] if u else None
        bases = [to_base(x, u)[1] for x in nums] if u else [None] * len(nums)
        return [{"num": x, "num_text": ("%g" % x), "unit": u, "family": fam, "base": b,
                 "numbers": nums, "bases": bases, "is_range": False} for x, b in zip(nums, bases)]
    # 三维尺寸：240×240×330 / 240x240x330 / 452*400*1350
    parts = re.split(r"\s*[×xX*]\s*", body)
    if len(parts) >= 2 and all(re.fullmatch(r"\d+(?:\.\d+)?", p.strip()) for p in parts):
        nums = [float(p.strip()) for p in parts]
        unit_eff = u or ("mm" if norm_unit == "" and len(nums) == 3 else u)
        fam, _ = to_base(nums[0], unit_eff)
        bases = [to_base(x, unit_eff)[1] for x in nums]
        return [{
            "num": nums[0], "num_text": ("%g" % nums[0]), "unit": unit_eff, "family": fam, "base": bases[0],
            "numbers": nums, "bases": bases, "is_range": False,
        }]
    # 单值：数值 + 可选尾部单位（如 "28 dB(A)" / "50"）
    m = re.search(r"(\d+(?:\.\d+)?)", body)
    if not m:
        return []
    # 只接受「主体是数字（可带括号/单位说明）」的数值参数，避免从 "3档"、"50W" 以外的长文本里乱抓
    prefix = body[: m.start()].strip(" （(约≈大约")
    suffix = body[m.end():].strip()
    if prefix and not re.fullmatch(r"[约≈<>≤≥~～]", prefix):
        return []
    # 尾部可能带单位或条件说明：最多接受 "dB(A)" / "W" / "档" 之类
    tail_ok = ""
    if suffix:
        m_tail = re.match(r"\s*([A-Za-z³²/]+(?:\([A-Z]\))?|分贝|瓦|伏|毫米|厘米|公斤|千克|档|挡|片|元|小时|米|度)", suffix)
        if m_tail:
            tail_ok = m_tail.group(1)
            rest = suffix[m_tail.end():].strip(" （()）")
            if rest and not re.fullmatch(r"[A-Za-z0-9\u4e00-\u9fff（）()]*", rest):
                pass
        elif not re.fullmatch(r"[（(][^）)]{0,12}[）)]", suffix) and not re.fullmatch(r"[A-Za-z()（）\-]{0,10}", suffix):
            return []
    unit_eff = u or normalize_unit(tail_ok)
    num = _num_float(m.group(1))
    fam, base = to_base(num, unit_eff)
    return [{
        "num": num, "num_text": m.group(1), "unit": unit_eff, "family": fam, "base": base,
        "numbers": [num], "bases": [base], "is_range": False,
    }]


def value_signature(value: str, unit: str = "") -> tuple:
    """用于冲突比较：数值事实 → (family, 基数集合, is_range)；文本 → 小写文本。"""
    nums = extract_fact_numbers(value, unit)
    if nums:
        out = []
        for n in nums:
            fam = n.get("family") or "unit:" + (n.get("unit") or "")
            if n.get("is_range"):
                out.append((fam, "range", round(n.get("base") or 0, 4), round(n.get("base2") or 0, 4)))
            else:
                bases = n.get("bases") or [n.get("base")]
                out.append((fam, "multi" if len(bases) > 1 else "single",
                            tuple(round(x, 4) if x is not None else None for x in bases)))
        return tuple(out)
    text = re.sub(r"\s+", "", str(value or "")).lower()
    return (("text", text),)


def values_equal(value_a, unit_a, value_b, unit_b) -> bool:
    """两个参数值是否等价（换算后数值/文本一致）。"""
    return value_signature(value_a, unit_a) == value_signature(value_b, unit_b)


# ---------------------------------------------------------------- 测试条件

_CN_NUM = {"一": "1", "二": "2", "两": "2", "三": "3", "四": "4", "五": "5",
           "六": "6", "七": "7", "八": "8", "九": "9", "十": "10"}

_GEAR_RE = re.compile(
    r"(?:第?\s*([一二两三四五六七八九十\d]{1,3})\s*档(?:位)?|"
    r"(低|中|高)档(?:位)?|(最大|最小|最高|最低|睡眠|静音|强|弱|柔风|自然风?)档(?:位)?)"
)


def normalize_condition(text: str) -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    s = s.replace("挡", "档").replace("档位", "档")
    s = re.sub(r"\s+", "", s)

    def _cn(m):
        ch = m.group(1)
        return _CN_NUM.get(ch, ch) + "档"

    s = re.sub(r"([一二两三四五六七八九十]{1,2})档", _cn, s)
    # 常见同义归并
    s = s.replace("最低档", "1档").replace("最小档", "1档")
    s = s.replace("低档", "低档")
    return s.lower()


def condition_tokens(cond: str) -> list:
    """把测试条件文本拆成可比对的条件标记（档位 / 距离 / 其他）。"""
    s = str(cond or "")
    if not s:
        return []
    out = []
    ns = normalize_condition(s)
    for m in re.finditer(r"(?:第?\d{1,3}档|低档|中档|高档|最大档|最小档|最高档|最低档|睡眠档|静音档|强档|弱档|柔风档|自然风档)", ns):
        tok = m.group(0)
        tok = tok.replace("第", "")
        if tok not in out:
            out.append(tok)
    for m in re.finditer(r"(?:距(?:离)?\s*(\d+(?:\.\d+)?)\s*(?:米|m)(?!m|[A-Za-z²³])|(?<![\d.])(\d+(?:\.\d+)?)\s*(?:米|m)(?!m|[A-Za-z²³])(?:处|距离)?)", s):
        val = m.group(1) or m.group(2)
        if val:
            tok = f"距离{('%g' % float(val))}米"
            if tok not in out:
                out.append(tok)
    return out


def extract_condition_hint(text: str) -> str:
    """从声明上下文中抽取测试条件（档位/距离等），返回归一化条件串（多个用；连接）。"""
    toks = condition_tokens(text or "")
    return "；".join(toks)


def condition_matches(claim_cond: str, fact_cond: str) -> bool:
    """声明条件与事实条件是否兼容：声明无限定 → 通过；声明有限定 → 事实必须含相同限定。"""
    ctoks = condition_tokens(claim_cond)
    if not ctoks:
        return True
    ftoks = condition_tokens(fact_cond)
    if not ftoks:
        return False
    return all(any(t == f or t in f or f in t for f in ftoks) for t in ctoks)


# ---------------------------------------------------------------- 参数名线索

KEY_HINT_GROUPS = [
    ("售价", ("售价", "价格", "定价", "到手价", "官方价", "报价", "现价", "促销价", "活动价", "价格")),
    ("功率", ("额定功率", "输入功率", "电机功率", "功率", "功耗")),
    ("噪声", ("噪声", "噪音", "声压", "分贝噪音")),
    ("风量", ("送风量", "风量")),
    ("重量", ("整机重量", "净重", "毛重", "重量")),
    ("尺寸", ("产品尺寸", "机身尺寸", "整机尺寸", "尺寸", "长宽高")),
    ("风速档位", ("风速档位", "档位", "档数", "风力档", "档调速", "档风速", "档可调")),
    ("扇叶数量", ("扇叶数量", "扇叶", "风叶", "叶片")),
    ("上市时间", ("上市时间", "上市日期", "发布时间")),
    ("遥控距离", ("遥控距离",)),
    ("定时", ("定时",)),
    ("遥控", ("遥控",)),
    ("摇头", ("摇头",)),
]


def key_hint_from_context(context: str) -> tuple:
    """从声明所在句/上下文里找参数名线索，返回参数名关键词元组（空 = 无线索）。"""
    ctx = str(context or "")
    if not ctx:
        return ()
    for key, hints in KEY_HINT_GROUPS:
        for h in hints:
            if h in ctx:
                return (key,)
    return ()


def fact_key_matches_hint(fact_key: str, hint_keys) -> bool:
    if not hint_keys:
        return True
    fk = str(fact_key or "")
    return any(h in fk or fk in h for h in hint_keys)


# ---------------------------------------------------------------- 结构化已核验事实

def build_verified_facts(product) -> list:
    """从商品知识库提取「已核验」参数事实（唯一可用于正式内容的商品事实集）。"""
    model = str(getattr(product, "model", "") or "").strip()
    facts = []
    for p in getattr(product, "params", None) or []:
        if not bool(getattr(p, "verified", False)):
            continue
        if str(getattr(p, "verify_status", "") or "") == "conflict":
            continue
        value = str(getattr(p, "value", "") or "").strip()
        unit = normalize_unit(getattr(p, "unit", "") or "")
        nums = extract_fact_numbers(value, unit)
        facts.append({
            "param_id": getattr(p, "id", None),
            "model": model,
            "category": str(getattr(p, "category", "") or ""),
            "key": str(getattr(p, "key", "") or ""),
            "value": value,
            "unit": unit,
            "raw_unit": str(getattr(p, "raw_unit", "") or ""),
            "test_conditions": str(getattr(p, "test_conditions", "") or ""),
            "source": str(getattr(p, "source", "") or ""),
            "source_url": str(getattr(p, "source_url", "") or ""),
            "evidence_quote": str(getattr(p, "evidence_quote", "") or ""),
            "version": getattr(p, "version", 1) or 1,
            "numbers": nums,
            "text_norm": re.sub(r"\s+", "", value).lower(),
        })
    return facts


# ---------------------------------------------------------------- 文章数字声明抽取

_NUM_UNIT_PATTERN = (
    r"(?<![\d.A-Za-z])"
    r"(\d+(?:\.\d+)?(?:\s*[×xX*]\s*\d+(?:\.\d+)?)*)\s*"
    r"(kW(?!h)|W|瓦特|瓦|dB|分贝|kg|公斤|千克|mm|毫米|cm|厘米|m³/min|m3/min|立方米/分钟|m³/分钟|"
    r"m³/h|m3/h|CFM|档|挡|片|元|块钱|块|小时|h(?![A-Za-z])|rpm|转/分)"
)


def iter_numeric_claims(text: str) -> list:
    """抽取文章中的「数字+单位」声明（含位置 / 原串 / 单位 / 数值）。"""
    out = []
    for m in re.finditer(_NUM_UNIT_PATTERN, text or "", flags=re.IGNORECASE):
        raw_num, raw_unit = m.group(1), m.group(2)
        # 规范化单位
        unit = normalize_unit(raw_unit)
        # 排除明显非声明：如 "3.5mm 耳机孔" 之类不在我们单位表里的也行，保留由上层比对
        # 多值尺寸
        num_parts = re.split(r"\s*[×xX*]\s*", raw_num)
        nums = []
        for s in num_parts:
            try:
                nums.append(float(s))
            except Exception:
                nums = []
                break
        if not nums:
            continue
        family, base = to_base(nums[0], unit)
        bases = [to_base(x, unit)[1] for x in nums] if family else [None] * len(nums)
        out.append({
            "match": m.group(0).strip(),
            "num_text": raw_num.strip(),
            "raw_unit": raw_unit,
            "unit": unit,
            "family": family,
            "nums": nums,
            "num": nums[0],
            "bases": bases,
            "base": base,
            "multi": len(nums) > 1,
            "start": m.start(),
            "end": m.end(),
        })
    return out


def sentence_around(text: str, start: int, end: int) -> str:
    """取声明所在的句子（以中文句号/问号/感叹号/换行/分号为界）。"""
    left = 0
    for sep in ("。", "！", "？", "\n", "；", ";"):
        i = text.rfind(sep, 0, start)
        if i + 1 > left:
            left = i + 1
    right = len(text)
    for sep in ("。", "！", "？", "\n", "；", ";"):
        j = text.find(sep, end)
        if j != -1 and j < right:
            right = j
    return text[left:right].strip()


def match_claim_to_facts(claim: dict, facts: list, require_condition: bool = True) -> list:
    """把一个数字声明匹配到已核验事实列表；返回所有匹配事实（带证据字段）。"""
    fam = claim.get("family")
    if not fam:
        return []
    matched = []
    for f in facts:
        for n in f.get("numbers") or []:
            if n.get("family") != fam:
                continue
            if claim.get("multi"):
                fbases = n.get("bases") or []
                if len(fbases) != len(claim["bases"]):
                    continue
                if all(_close(a, b) for a, b in zip(fbases, claim["bases"])):
                    matched.append(f)
                    break
            else:
                # 同 family 换算后相等即可（如 240cm == 2400mm）；三维尺寸/多值/范围事实按各分量匹配
                fbases = n.get("bases") or ([n.get("base")] if n.get("base") is not None else [])
                if claim.get("num") is not None and any(_close(b, claim.get("base")) for b in fbases):
                    matched.append(f)
                    break
    return matched


def _close(a, b) -> bool:
    if a is None or b is None:
        return False
    try:
        a, b = float(a), float(b)
    except Exception:
        return False
    return abs(a - b) <= max(1e-6, abs(b) * 1e-6)


def clause_around(text: str, start: int, end: int) -> str:
    """取声明所在小句（按 ，,、；;。！？换行 切分，括号内逗号不切），避免相邻参数串扰。"""
    delims = "，,、；;。\n！？!?｜|→+/／"
    l, depth = start, 0
    while l > 0:
        ch = text[l - 1]
        if ch in "）)":
            depth += 1
        elif ch in "（(":
            depth = max(0, depth - 1)
        elif depth == 0 and ch in delims:
            break
        l -= 1
    r, depth = end, 0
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
