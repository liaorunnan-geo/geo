# -*- coding: utf-8 -*-
"""规则提取器（电风扇领域）：无 LLM 时按关键词/正则提取。

原则：只提取文本中明确出现的信息；每条参数附「原文摘录」作为数据来源；
测试条件只在原文出现相关表述时填写，否则留空，绝不编造。
"""
import re

BRANDS = [
    "美的", "Midea", "格力", "Gree", "小米", "米家", "艾美特", "Airmate", "奥克斯", "AUX",
    "先锋", "志高", "澳柯玛", "海尔", "戴森", "Dyson", "荣事达", "康佳", "长虹", "苏泊尔",
    "松下", "飞利浦", "东芝", "西屋", "华生", "钻石牌",
]

FEATURES = [("摇头", r"摇头"), ("定时", r"定时"), ("遥控", r"遥控"),
            ("智能控制", r"(?:智能|APP|手机控制|WiFi|Wi-Fi|语音控制)")]
SELLING_POINTS = [("静音", r"静音|低噪"), ("节能", r"节能|省电|一级能效"), ("大风量", r"大风量|强风|风量大"),
                  ("易拆洗", r"易拆洗|可拆洗|拆洗"), ("便携", r"便携|轻便|折叠|台地两用")]
SCENES = ["卧室", "客厅", "宿舍", "办公室"]

UNIT_ALIASES = {
    "立方米/分钟": "m³/min", "m3/min": "m³/min", "m³/min": "m³/min", "m³/分钟": "m³/min",
    "m³/h": "m³/h", "m3/h": "m³/h", "CFM": "CFM",
}


def _snippet(text: str, start: int, end: int, pad: int = 20) -> str:
    s = max(0, start - pad)
    e = min(len(text), end + pad)
    return re.sub(r"\s+", " ", text[s:e]).strip()


def _find_test_cond(text: str, m) -> str:
    """只在匹配值同一行的紧邻前后半句中找测试条件，避免跨行误挂到别的参数上。"""
    line_start = text.rfind("\n", 0, m.start()) + 1
    line_end = text.find("\n", m.end())
    if line_end == -1:
        line_end = len(text)
    line = text[line_start:line_end]
    after = line[m.end() - line_start: m.end() - line_start + 48]
    before = line[max(0, m.start() - line_start - 32): m.start() - line_start]
    kw = r"(?:距|距离|测得|实测|测试|标准|工况|环境下|条件下|米处)"
    pat = r"[（(]?[^，。；;（()）\n]{0,14}" + kw + r"[^，。；;（()）\n]{0,14}[）)]?"
    for chunk in (after, before):
        mm = re.search(pat, chunk)
        if mm:
            return mm.group(0).strip("（）() ")
    return ""


def _add(params, category, key, value, unit, source, test_conditions=""):
    if value in (None, ""):
        return
    params.append({
        "category": category, "key": key, "value": str(value).strip(),
        "unit": unit, "source": source, "test_conditions": test_conditions,
    })


def _first(text, patterns):
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            return m
    return None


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
            _add(params, "基础信息", "品牌", b, "", f"原文摘录：{_snippet(text, m.start(), m.end())}")
            break

    # 型号
    m = _first(text, [r"型号[：:\s]*([A-Za-z0-9][A-Za-z0-9\-_+/\.]{1,24})"])
    if m:
        product["model"] = m.group(1)
        _add(params, "基础信息", "型号", m.group(1), "", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    # 售价
    m = _first(text, [
        r"[¥￥]\s*(\d+(?:\.\d+)?)",
        r"(?:售价|价格|到手价|活动价|促销价)[^0-9\n]{0,6}(\d+(?:\.\d+)?)\s*元?",
        r"(\d+(?:\.\d+)?)\s*元",
    ])
    if m:
        product["price"] = m.group(1)
        _add(params, "基础信息", "售价", m.group(1), "元", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    # 上市时间
    m = _first(text, [r"(?:上市时间|上市日期|发布时间|上市年份)[：:\s]*((?:19|20)\d{2}\s*[年\-/.]\s*\d{1,2}\s*月?)"])
    if m:
        v = re.sub(r"\s+", "", m.group(1))
        v = re.sub(r"[年月]", "-", v).strip("-")
        product["release_date"] = v
        _add(params, "基础信息", "上市时间", v, "", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    # 功率
    m = _first(text, [r"(?:额定功率|电机功率|输入功率|功率)[^0-9\n]{0,8}(\d+(?:\.\d+)?)\s*(?:W|瓦)(?![hH])"])
    if m:
        q = _snippet(text, m.start(), m.end())
        _add(params, "技术参数", "功率", m.group(1), "W", f"原文摘录：{q}", _find_test_cond(text, m))

    # 噪声
    m = _first(text, [r"(?:噪声|噪音|声压)[^0-9\n]{0,10}(\d+(?:\.\d+)?)\s*(?:dB|分贝)"])
    if m:
        q = _snippet(text, m.start(), m.end())
        _add(params, "技术参数", "噪声", m.group(1), "dB", f"原文摘录：{q}", _find_test_cond(text, m))

    # 风量
    m = _first(text, [r"(?:风量|送风量)[^0-9\n]{0,10}(\d+(?:\.\d+)?)\s*(m³/min|m3/min|立方米/分钟|m³/分钟|m³/h|m3/h|CFM)"])
    if m:
        q = _snippet(text, m.start(), m.end())
        _add(params, "技术参数", "风量", m.group(1), UNIT_ALIASES.get(m.group(2), m.group(2)),
             f"原文摘录：{q}", _find_test_cond(text, m))

    # 尺寸
    m = _first(text, [r"(?:尺寸|机身尺寸|整机尺寸|产品尺寸)[^0-9\n]{0,10}(\d{2,4}(?:\.\d+)?)\s*(?:mm|毫米)?\s*[×xX\*]\s*(\d{2,4}(?:\.\d+)?)\s*(?:mm|毫米)?\s*[×xX\*]\s*(\d{2,4}(?:\.\d+)?)"])
    if m:
        q = _snippet(text, m.start(), m.end())
        _add(params, "技术参数", "尺寸", f"{m.group(1)}×{m.group(2)}×{m.group(3)}", "mm",
             f"原文摘录：{q}", _find_test_cond(text, m))

    # 重量
    m = _first(text, [r"(?:净重|产品重量|整机重量|重量)[^0-9\n]{0,8}(\d+(?:\.\d+)?)\s*(?:kg|KG|公斤|千克)"])
    if m:
        q = _snippet(text, m.start(), m.end())
        _add(params, "技术参数", "重量", m.group(1), "kg", f"原文摘录：{q}", _find_test_cond(text, m))

    # 扇叶数量
    m = _first(text, [r"(\d{1,2})\s*片\s*(?:扇叶|风叶|叶)", r"(?:扇叶|风叶)(?:数量)?[^0-9\n]{0,4}(\d{1,2})\s*片?"])
    if m:
        val = m.group(1) or m.group(2)
        _add(params, "技术参数", "扇叶数量", val, "片", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    # 电机类型
    m = _first(text, [r"(直流变频电机|直流无刷电机|无刷直流电机|无刷电机|直流电机|交流电机|变频电机|DC电机|BLDC)"])
    if m:
        val = "无刷直流电机" if m.group(1) == "BLDC" else m.group(1)
        _add(params, "技术参数", "电机类型", val, "", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    # 风速档位
    m = _first(text, [r"(\d{1,2})\s*[档挡]", r"(?:风速|风力)[^0-9\n]{0,6}(\d{1,2})\s*[档挡]"])
    if m:
        _add(params, "产品功能", "风速档位", f"{m.group(1)}档", "", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    # 产品功能（存在即「支持」）
    for key, pat in FEATURES:
        m = re.search(pat, text)
        if m:
            _add(params, "产品功能", key, "支持", "", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    # 核心卖点
    for key, pat in SELLING_POINTS:
        m = re.search(pat, text)
        if m:
            _add(params, "核心卖点", key, "主打", "", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    # 适用场景
    for scene in SCENES:
        m = re.search(scene, text)
        if m:
            _add(params, "适用场景", scene, "适用", "", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    # ---- 参数表型排版补充（如官网规格表：'额定功率（W）' 换行 '50'、'长452x宽400x高1350'）----
    def _has(key):
        return any(p["key"] == key for p in params)

    if not _has("功率"):
        m = re.search(r"(?:额定功率|输入功率|电机功率|功率)\s*[（(]\s*[Ww瓦]?\s*[）)]\s*[:：]?\s*(\d+(?:\.\d+)?)", text)
        if m:
            _add(params, "技术参数", "功率", m.group(1), "W", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    if not _has("噪声"):
        m = re.search(r"(?:最大)?噪[声音]值?\s*[（(]\s*(?:dB|分贝)?\s*[）)]\s*[:：]?\s*(\d+(?:\.\d+)?)", text)
        if m:
            _add(params, "技术参数", "噪声", m.group(1), "dB", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    if not _has("风量"):
        m = re.search(r"风量\s*[（(]\s*(m3/min|m³/min|立方米/分钟|m³/h|m3/h|CFM)\s*[）)]\s*[:：]?\s*(\d+(?:\.\d+)?)", text)
        if m:
            _add(params, "技术参数", "风量", m.group(2), UNIT_ALIASES.get(m.group(1), m.group(1)),
                 f"原文摘录：{_snippet(text, m.start(), m.end())}")

    if not _has("尺寸"):
        m = re.search(r"长\s*(\d{2,4}(?:\.\d+)?)\s*(?:mm|毫米)?\s*[xX×\*]\s*宽\s*(\d{2,4}(?:\.\d+)?)\s*(?:mm|毫米)?\s*[xX×\*]\s*高\s*(\d{2,4}(?:\.\d+)?)", text)
        if m:
            _add(params, "技术参数", "尺寸", f"{m.group(1)}×{m.group(2)}×{m.group(3)}", "mm",
                 f"原文摘录：{_snippet(text, m.start(), m.end())}")

    if not _has("重量"):
        m = re.search(r"(?:净重|重量)\s*[（(]\s*(?:kg|KG|公斤)?\s*[）)]\s*[:：]?\s*(\d+(?:\.\d+)?)", text)
        if m:
            _add(params, "技术参数", "重量", m.group(1), "kg", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    if not _has("扇叶数量"):
        m = re.search(r"(?:扇叶片数|扇叶数量|叶片数|扇叶数)\s*(?:[（(]\s*片?\s*[）)])?\s*[:：]?\s*(\d{1,2})", text)
        if m:
            _add(params, "技术参数", "扇叶数量", m.group(1), "片", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    if not _has("风速档位"):
        m = re.search(r"(?:档位|风速档位)\s*[（(]\s*档?\s*[）)]\s*[:：]?\s*(\d{1,2})", text)
        if m:
            _add(params, "产品功能", "风速档位", f"{m.group(1)}档", "", f"原文摘录：{_snippet(text, m.start(), m.end())}")

    return {"product": product, "params": params}
