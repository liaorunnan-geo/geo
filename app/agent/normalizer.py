# -*- coding: utf-8 -*-
"""参数清洗与标准化（v0.7）：单位归一、空白规整、多测试条件并存、保留来源/原始单位/原文证据。"""
import json
import re

from ..templates import CATEGORIES
from . import factlib

UNIT_ALIASES = {
    "瓦": "W", "w": "W", "瓦特": "W",
    "分贝": "dB", "db": "dB", "DB": "dB", "dB(A)": "dB", "db(a)": "dB",
    "公斤": "kg", "千克": "kg", "KG": "kg",
    "毫米": "mm", "厘米": "cm",
    "挡": "档",
    "转/分": "rpm", "r/min": "rpm",
    "立方米/分钟": "m³/min", "m3/min": "m³/min", "m³/分钟": "m³/min",
    "立方米/小时": "m³/h", "m3/h": "m³/h", "m³/小时": "m³/h",
}

_CAT_SET = set(CATEGORIES)


def _norm_unit(unit: str) -> str:
    u = str(unit or "").strip()
    if u in UNIT_ALIASES:
        return UNIT_ALIASES[u]
    if u.lower() in UNIT_ALIASES:
        return UNIT_ALIASES[u.lower()]
    return factlib.normalize_unit(u) or u


def normalize_params(params):
    """输入 list[dict] → 清洗后的 list[dict]。

    - 去重签名 = (category, key, 归一化测试条件, 数值/文本签名, unit)：同条件同值才去重；
      **同一参数不同测试条件（低档噪声 26dB / 高档噪声 55dB）全部保留**。
    - 保留 raw_unit（原始单位）、unit（归一单位）、test_conditions、source、source_url、
      evidence_quote（原文证据）、extract_method、conflict_flag / conflict_detail / verify_status。
    """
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
        unit_raw = str(p.get("unit") or "").strip()
        unit = _norm_unit(unit_raw)
        raw_unit = str(p.get("raw_unit") or unit_raw or unit).strip()
        cond = str(p.get("test_conditions") or "").strip()
        cond_norm = factlib.normalize_condition(cond) if cond else ""
        source = str(p.get("source") or "").strip()
        evidence = str(p.get("evidence_quote") or "").strip()
        # 若来源本身就是「原文摘录：xxx」而 evidence 为空，则回填原文证据
        if not evidence and source.startswith("原文摘录："):
            evidence = source[len("原文摘录："):].strip()
        conflict_flag = bool(p.get("conflict_flag"))
        conflict_detail = p.get("conflict_detail") or ""
        if not isinstance(conflict_detail, str):
            conflict_detail = json.dumps(conflict_detail, ensure_ascii=False)
        verify_status = str(p.get("verify_status") or "").strip() or ("conflict" if conflict_flag else "pending")
        if conflict_flag:
            verify_status = "conflict"
        extract_method = str(p.get("extract_method") or "").strip() or "rule"
        sig = (category, key, cond_norm, factlib.value_signature(value, unit), unit)
        if sig in seen:
            continue
        seen.add(sig)
        out.append({
            "category": category,
            "key": key,
            "value": value,
            "unit": unit,
            "raw_unit": raw_unit,
            "source": source,
            "source_url": str(p.get("source_url") or "").strip(),
            "test_conditions": cond,
            "evidence_quote": evidence,
            "extract_method": extract_method,
            "conflict_flag": conflict_flag,
            "conflict_detail": conflict_detail,
            "verify_status": verify_status,
        })
    return out
