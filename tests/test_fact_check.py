# -*- coding: utf-8 -*-
"""三、结构化事实核验回归测试（content_writer.validate_article）。"""
from app.agent import content_writer
from app.models import Product, ProductParam


def _product(params, brand="美的", model="AB12", name="美的AB12风扇"):
    p = Product(id=1, name=name, brand=brand, model=model, category="电风扇", price="199")
    out = []
    for i, d in enumerate(params, 1):
        prm = ProductParam(
            id=i, product_id=1, category=d.get("category", "技术参数"), key=d["key"],
            value=d["value"], unit=d.get("unit", ""), raw_unit=d.get("raw_unit", d.get("unit", "")),
            source=d.get("source", "官网参数页"), source_url=d.get("source_url", ""),
            evidence_quote=d.get("evidence_quote", f"原文：{d['key']}{d['value']}{d.get('unit','')}"),
            test_conditions=d.get("test_conditions", ""),
            verified=d.get("verified", True),
            verify_status=d.get("verify_status", "verified" if d.get("verified", True) else "pending"),
            conflict_flag=d.get("conflict_flag", False), version=d.get("version", 1), extract_method="rule",
        )
        out.append(prm)
    p.params = out
    p.evidence = []
    return p


def _params():
    return [
        {"key": "功率", "value": "15", "unit": "W", "verified": True},
        {"key": "售价", "value": "199", "unit": "元", "verified": True},
        {"key": "噪声", "value": "26.6", "unit": "dB", "test_conditions": "1档", "verified": True,
         "evidence_quote": "1档噪声26.6dB"},
        {"key": "噪声", "value": "55", "unit": "dB", "test_conditions": "高档", "verified": True},
        {"key": "遥控", "value": "不支持", "category": "产品功能", "verified": True},
    ]


class _Q:
    id = 1
    question = "预算200元以内卧室风扇推荐"


def _check(article, params=None, questions=None):
    p = _product(params if params is not None else _params())
    return content_writer.validate_article(p, article, questions if questions is not None else [_Q()])


def test_counterexample_noise_15db_and_price_200_blocked():
    """核心反例：知识库功率15W、售价199；问题200元内；文章 噪声15dB、售价200元 → 必须失败。"""
    res = _check({"title": "美的AB12风扇推荐", "body": "美的AB12噪声15dB，售价200元，功率15W。"})
    assert res["passed"] is False
    errs = "；".join(res["errors"])
    assert "15dB" in errs
    assert "200元" in errs
    # 功率 15W 是核验通过的（不能因同时有 15dB 而漏掉正确绑定）
    matched = [v["match"] for v in res["verified_claims"]]
    assert any("15W" in m for m in matched)
    assert any(u["type"] == "price" for u in res["unverified_claims"])
    assert any(u["type"] == "param" for u in res["unverified_claims"])


def test_correct_claims_pass_and_bind_evidence():
    res = _check({
        "title": "美的AB12风扇参数解读",
        "body": "美的AB12额定功率15W，售价199元；一档噪声26.6dB，高档噪声55dB。",
    })
    assert res["passed"] is True, res["errors"]
    assert len(res["verified_claims"]) == 4
    for vc in res["verified_claims"]:
        assert vc["model"] == "AB12"
        assert vc["param_id"] in (1, 2, 3, 4)
        assert vc["key"] and vc["value"] and vc["unit"]
        assert vc["source"] == "官网参数页"
        assert vc["evidence_quote"]
    # 测试条件绑定：26.6dB → 1档；55dB → 高档
    cond26 = [v for v in res["verified_claims"] if v["value"] == "26.6"][0]
    assert cond26["test_conditions"] == "1档"
    cond55 = [v for v in res["verified_claims"] if v["value"] == "55"][0]
    assert cond55["test_conditions"] == "高档"


def test_unit_mismatch_cannot_borrow_number_from_other_param():
    # 知识库有 15W 的功率，但文章说「15dB」→ 不能因为数字 15 存在就通过
    res = _check({"title": "美的AB12", "body": "美的AB12非常安静，噪声约15dB。"})
    assert res["passed"] is False
    assert any("15dB" in e for e in res["errors"])


def test_question_number_not_used_as_product_fact():
    # 仅靠问题里的 200 元不能证明「售价200元」
    res = _check({"title": "美的AB12", "body": "售价200元，预算200元以内首选。"})
    assert res["passed"] is False
    assert any("200元" in e for e in res["errors"])
    # 预算语境本身只是提示，不阻断
    res2 = _check({"title": "美的AB12", "body": "如果预算在200元以内，可以看看美的AB12。"})
    assert res2["passed"] is True, res2["errors"]


def test_condition_mismatch_blocked():
    res = _check({"title": "美的AB12", "body": "美的AB12高档噪声26.6dB。"})
    assert res["passed"] is False
    assert any("26.6dB" in e for e in res["errors"])


def test_unverified_param_cannot_support_article():
    params = [
        {"key": "功率", "value": "15", "unit": "W", "verified": True},
        {"key": "噪声", "value": "26.6", "unit": "dB", "test_conditions": "1档", "verified": False},
    ]
    res = _check({"title": "美的AB12", "body": "一档噪声26.6dB。"}, params=params)
    assert res["passed"] is False
    assert any("26.6dB" in e for e in res["errors"])


def test_feature_claims_must_be_verified_and_not_contradicted():
    # 知识库明确「不支持遥控」→ 文章不能宣称支持
    res = _check({"title": "美的AB12", "body": "这款风扇支持遥控，使用方便。"})
    assert res["passed"] is False
    assert any("遥控" in e for e in res["errors"])
    # 知识库没有定时 → 宣称支持定时必须报错
    res2 = _check({"title": "美的AB12", "body": "支持定时关机，睡觉更省心。"})
    assert res2["passed"] is False
    assert any("定时" in e for e in res2["errors"])
    # 知识库支持遥控 + 文章正面宣称遥控 → 通过并记录 feature binding
    params = _params() + [{"key": "遥控", "value": "支持", "category": "产品功能", "verified": True}]
    # 注意：同一 key 两条遥控（一条不支持一条支持）是冲突；这里用纯支持集覆盖
    params = [x for x in params if not (x["key"] == "遥控" and x["value"] == "不支持")]
    res3 = _check({"title": "美的AB12", "body": "支持遥控，红外遥控距离约5米。"}, params=params)
    assert res3["passed"] is True, res3["errors"]
    assert any(f["claim"] == "遥控" for f in res3["feature_claims_verified"])


def test_facts_used_must_bind_verified_param_with_evidence():
    ok = _check({
        "title": "美的AB12", "body": "额定功率15W。",
        "facts_used": [{"key": "功率", "value": "15 W"}],
    })
    assert ok["passed"] is True, ok["errors"]
    fu = ok["facts_used"][0]
    assert fu["verified"] is True and fu["param_id"] == 1 and fu["evidence_quote"] and fu["model"] == "AB12"

    bad = _check({
        "title": "美的AB12", "body": "额定功率15W。",
        "facts_used": [{"key": "功率", "value": "20 W"}],
    })
    assert bad["passed"] is False
    assert any("事实清单" in e for e in bad["errors"])


def test_electricity_fee_and_budget_are_notes_not_facts():
    res = _check({
        "title": "美的AB12", "body": "按0.6元/度电、每晚8小时估算，一晚电费约0.24元；预算200元以内可以考虑。",
    })
    assert res["passed"] is True, res["errors"]
    assert res["notes"]
    assert not res["errors"]


def test_experience_claim_is_warning_not_fact_error():
    res = _check({"title": "美的AB12", "body": "额定功率15W，我实测一晚很安静。"})
    assert res["passed"] is True
    assert any("实测" in w or "亲历" in w for w in res["other_warnings"])
