# -*- coding: utf-8 -*-
"""v0.8 五维意图词字段 / 问题生成回归测试。"""
from app.agent import question_miner
from app.models import Product, ProductParam
from conftest import make_verified_product


def _orm_product():
    p = Product(id=1, name="美的AB12风扇", brand="美的", model="AB12", category="电风扇", price="199")
    p.params = [
        ProductParam(id=1, category="技术参数", key="功率", value="15", unit="W", verified=True),
        ProductParam(id=2, category="技术参数", key="噪声", value="26.6", unit="dB", test_conditions="1档", verified=True),
        ProductParam(id=3, category="产品功能", key="定时", value="支持", verified=True),
    ]
    return p


def test_rule_mining_covers_five_dimensions_and_fields():
    items = question_miner.rule_mining(_orm_product())
    assert len(items) >= 30
    dims = {x["intent_dimension"] for x in items}
    assert dims == set(question_miner.INTENT_DIMENSIONS), dims
    for x in items:
        assert x["intent"] in ["价格", "静音", "节能", "场景", "对比", "选购", "功能"]
        assert x["content_form"] == question_miner.DIMENSION_CONTENT_FORMS[x["intent_dimension"]]
        assert x["channel_suggestion"] == question_miner.DIMENSION_CHANNELS[x["intent_dimension"]]
        assert x["funnel_stage"] in question_miner.FUNNEL_STAGES
        assert isinstance(x["intent_elements"], dict)
        assert set(x["intent_elements"]) == {"location", "condition", "budget", "function", "emotion", "goal"}
    # 重点问题（5~10）覆盖五维
    key_dims = {x["intent_dimension"] for x in items if x["is_key"]}
    assert key_dims == set(question_miner.INTENT_DIMENSIONS), key_dims
    assert 5 <= sum(1 for x in items if x["is_key"]) <= 10


def test_normalize_items_maps_aliases_and_extracts_elements():
    raw = [
        {"intent": "静音", "intent_dimension": "情感与求助", "question": "晚上风扇太吵睡不着怎么办？",
         "intent_elements": {"emotion": "吵", "condition": "晚上"}, "priority": 90, "is_key": True},
        {"intent": "选购", "question": "2026 年静音风扇排行榜有哪些？", "priority": 80},
        {"intent": "对比", "question": "落地扇和循环扇哪个好？", "priority": 70},
        {"intent": "功能", "question": "风扇怎么拆洗？", "priority": 60},
        {"intent": "场景", "question": "学生宿舍适合买什么风扇？", "priority": 65},
    ]
    items = question_miner._normalize_items(raw)
    by_q = {x["question"]: x for x in items}
    a = by_q["晚上风扇太吵睡不着怎么办？"]
    assert a["intent_dimension"] == "emotion" and a["content_form"] == "情绪安抚+应急预案"
    assert a["funnel_stage"] == "decision"
    assert "晚上" in a["intent_elements"]["condition"] and "吵" in a["intent_elements"]["emotion"]
    assert by_q["2026 年静音风扇排行榜有哪些？"]["intent_dimension"] == "result"
    assert by_q["落地扇和循环扇哪个好？"]["intent_dimension"] == "comparison"
    assert by_q["风扇怎么拆洗？"]["intent_dimension"] == "task"
    assert by_q["学生宿舍适合买什么风扇？"]["intent_dimension"] == "scene"
    assert question_miner.classify_dimension("宝宝怕热又怕吵，风扇怎么选？") == "emotion"


def test_question_api_five_dim_fields_and_filter(client):
    p = make_verified_product(client, name="五维测试风扇")
    pid = p["id"]
    r = client.post(f"/api/products/{pid}/questions", json={
        "intent": "静音", "question": "晚上风扇声音太吵睡不着怎么办？",
        "intent_dimension": "emotion", "intent_elements": {"emotion": "睡不着", "condition": "晚上"},
        "funnel_stage": "decision", "is_key": True, "priority": 88,
    })
    assert r.status_code == 201, r.text
    q = r.json()
    assert q["intent_dimension"] == "emotion" and q["intent_dimension_label"] == "情感与求助"
    assert q["content_form"] == "情绪安抚+应急预案"
    assert "公众号" in q["channel_suggestion"]
    assert q["intent_elements"]["emotion"] == "睡不着"
    # 默认归类
    r2 = client.post(f"/api/products/{pid}/questions", json={"intent": "选购", "question": "2026 年静音风扇排行榜有哪些？"})
    assert r2.status_code == 201 and r2.json()["intent_dimension"] == "result"
    # 列表带五维分布
    lst = client.get(f"/api/products/{pid}/questions").json()
    assert lst["total"] == 2
    dims = {d["key"]: d["count"] for d in lst["dimensions"]}
    assert dims["emotion"] == 1 and dims["result"] == 1
    # PATCH 维度 → content_form/channel 同步
    qid = q["id"]
    up = client.patch(f"/api/questions/{qid}", json={"intent_dimension": "comparison"})
    assert up.status_code == 200
    assert up.json()["content_form"] == "对比文/评测" and "什么值得买" in up.json()["channel_suggestion"]
    # 过滤
    flt = client.get(f"/api/questions?product_id={pid}&dimension=result").json()
    assert len(flt) == 1 and flt[0]["intent_dimension"] == "result"
    bad = client.post(f"/api/products/{pid}/questions", json={"intent": "选购", "question": "x", "intent_dimension": "bad"})
    assert bad.status_code == 400


def test_generate_questions_uses_rule_fallback_and_five_dims(client):
    p = make_verified_product(client, name="五维生成风扇")
    pid = p["id"]
    r = client.post(f"/api/products/{pid}/questions/generate")
    assert r.status_code == 201, r.text
    job = client.get(f"/api/jobs/{r.json()['job_id']}").json()
    assert job["status"] == "success", job["log"]
    lst = client.get(f"/api/products/{pid}/questions").json()
    assert lst["total"] >= 30
    dims = {d["key"]: d["count"] for d in lst["dimensions"]}
    assert all(dims[d] >= 1 for d in question_miner.INTENT_DIMENSIONS), dims
    assert all(q["intent_dimension"] in question_miner.INTENT_DIMENSIONS for q in lst["questions"])
    # 未核验参数的商品拒绝挖掘
    rp = client.post("/api/products", json={"name": "未核验", "brand": "测试", "model": "X", "category": "电风扇", "price": "99"})
    pid2 = rp.json()["id"]
    bad = client.post(f"/api/products/{pid2}/questions/generate")
    assert bad.status_code == 400 and "核验" in bad.json()["detail"]
