# -*- coding: utf-8 -*-
"""参数清洗与标准化：单位归一、空白规整、去重。"""
import re

from ..templates import CATEGORIES

UNIT_ALIASES = {
    "瓦": "W", "w": "W",
    "分贝": "dB", "db": "dB", "DB": "dB",
    "公斤": "kg", "千克": "kg", "KG": "kg",
    "毫米": "mm", "厘米": "cm",
    "挡": "档",
    "转/分": "rpm", "r/min": "rpm",
    "立方米/分钟": "m³/min", "m3/min": "m³/min", "m³/分钟": "m³/min",
}

_CAT_SET = set(CATEGORIES)


def normalize_params(params):
    """输入 list[dict] → 清洗后的 list[dict]，按 (category, key) 去重。"""
    out, seen = [], set()
    for p in params or []:
        if not isinstance(p, dict):
            continue
        key = str(p.get("key") or "").strip()
        if not key:
            continue
        category = str(p.get("category") or "").strip()
        if category not in _CAT_SET:
            category = "技术参数"
        value = p.get("value")
        value = "" if value is None else str(value).strip()
        if not value:
            continue
        value = re.sub(r"\s+", " ", value)
        unit = str(p.get("unit") or "").strip()
        unit = UNIT_ALIASES.get(unit, unit)
        sig = (category, key)
        if sig in seen:
            continue
        seen.add(sig)
        out.append({
            "category": category,
            "key": key,
            "value": value,
            "unit": unit,
            "source": str(p.get("source") or "").strip(),
            "test_conditions": str(p.get("test_conditions") or "").strip(),
        })
    return out
