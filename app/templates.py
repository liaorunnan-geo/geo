# -*- coding: utf-8 -*-
"""商品知识库六类信息模板（以电风扇为例）。"""

CATEGORIES = ["基础信息", "技术参数", "产品功能", "核心卖点", "适用场景", "证明材料"]

FIELD_HINTS = {
    "基础信息": [("品牌", ""), ("型号", ""), ("名称", ""), ("售价", "元"), ("上市时间", "")],
    "技术参数": [("功率", "W"), ("尺寸", "mm"), ("重量", "kg"), ("风量", "m³/min"), ("噪声", "dB"), ("扇叶数量", "片"), ("电机类型", "")],
    "产品功能": [("摇头", ""), ("定时", ""), ("遥控", ""), ("风速档位", "档"), ("智能控制", "")],
    "核心卖点": [("静音", ""), ("节能", ""), ("大风量", ""), ("易拆洗", ""), ("便携", "")],
    "适用场景": [("卧室", ""), ("客厅", ""), ("宿舍", ""), ("办公室", "")],
    "证明材料": [("产品说明书", ""), ("检测报告", ""), ("实测数据", ""), ("真实用户评价", ""), ("商品链接", "")],
}

STATUS_LABELS = {"draft": "草稿", "pending_review": "待审核", "verified": "已入库", "rejected": "已驳回"}

# 用户问题挖掘的 7 类意图（模块二）
QUESTION_INTENTS = ["价格", "静音", "节能", "场景", "对比", "选购", "功能"]

# AI 推荐分析（模块三）默认监测的引擎
AI_ENGINES = ["豆包", "DeepSeek", "Kimi"]


def meta() -> dict:
    return {
        "categories": [
            {"category": c, "fields": [{"key": k, "unit": u} for k, u in FIELD_HINTS[c]]}
            for c in CATEGORIES
        ],
        "statuses": STATUS_LABELS,
        "question_intents": QUESTION_INTENTS,
        "question_targets": {"min": 30, "max": 50, "key_min": 5, "key_max": 10},
        "ai_engines": AI_ENGINES,
    }


def completeness(param_keys) -> int:
    """按模板字段覆盖度计算完整度（0-100）。param_keys: {(category, key)}"""
    total = sum(len(v) for v in FIELD_HINTS.values())
    hit = sum(1 for c in CATEGORIES for k, _ in FIELD_HINTS[c] if (c, k) in param_keys)
    return round(hit * 100 / total) if total else 0
