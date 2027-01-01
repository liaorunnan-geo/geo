# -*- coding: utf-8 -*-
"""三、结构化事实核验回归测试（content_writer.validate_article）。"""
import json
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


def test_fake_experience_claim_blocks_without_verified_test_evidence():
    """v0.7.3（E-E-A-T 红线）：无已核验实测数据时，「实测 / 亲测 / 自用」等亲历式表述阻断审核；有证据才降为提醒。"""
    res = _check({"title": "美的AB12", "body": "额定功率15W，我实测一晚很安静。"})
    assert res["passed"] is False
    assert any("实测" in e or "亲历" in e for e in res["errors"])
    # 知识库有已核验的「证明材料 · 实测数据」时，仅提醒不阻断
    params = _params() + [{"key": "实测数据", "value": "第三方检测报告：一档噪声 26.6 dB",
                           "category": "证明材料", "verified": True}]
    ok = _check({"title": "美的AB12", "body": "额定功率15W。一档噪声26.6 dB（实测数据）。"}, params=params)
    assert ok["passed"] is True, ok["errors"]
    assert any("实测" in w or "亲历" in w for w in ok["other_warnings"])


def _structured_params():
    return [
        {"key": "售价", "value": "219", "unit": "元"},
        {"key": "功率", "value": "3", "unit": "W", "test_conditions": "一档"},
        {"key": "功率", "value": "18", "unit": "W", "test_conditions": "最大档"},
        {"key": "噪声", "value": "24", "unit": "dB", "test_conditions": "一档，距风扇1米处"},
        {"key": "噪声", "value": "56", "unit": "dB", "test_conditions": "最大档，距风扇1米处"},
        {"key": "风量", "value": "15", "unit": "m³/min", "test_conditions": "最大档"},
        {"key": "尺寸", "value": "230×230×320", "unit": "mm"},
        {"key": "重量", "value": "1.2", "unit": "kg"},
        {"key": "风速档位", "value": "9", "unit": "档"},
        {"key": "摇头", "value": "左右 90° 自动摇头 + 上下 45° 手动俯仰", "category": "产品功能"},
        {"key": "定时", "value": "1 / 2 / 3 / 6", "unit": "小时", "category": "产品功能"},
        {"key": "遥控", "value": "不支持", "category": "产品功能"},
        {"key": "易拆洗", "value": "前网罩卡扣式设计，可拆下水洗", "category": "核心卖点"},
    ]


def test_structured_lists_with_units_conditions_and_budget_title_pass():
    """结构化清单（｜/→/括号条件）、m³/min 与 mm 不被当成距离、9档、元档标题、无遥控/可拆洗 不误报。"""
    body = (
        "岚川 LC-90 是一台售价 219 元的桌面循环扇，一档噪声 24 dB(A)（1米距离），一档功率 3 W，最大档风量 15 m³/min。\n"
        "• 尺寸/重量：230×230×320 mm｜1.2 kg（带提手）\n"
        "• 风速档位：9 档｜噪声：24 dB(A)（一档，1米）→ 56 dB(A)（最大档，1米）\n"
        "• 功率：3 W（一档）→ 18 W（最大档）\n"
        "支持 9 档调速与左右 90° 自动摇头；支持 1 / 2 / 3 / 6 小时四档机械定时，非APP控制；前网罩可拆洗；不支持遥控、无遥控。\n"
        "最大档风量 15 m³/min（测试条件：最大档）。\n"
        "按 0.6 元/度电、每晚 8 小时估算，耗电约 0.024 kWh，电费约 1.4 分钱。\n"
        "总结：易用（9档+定时+自动摇头）；一档噪声 24 dB(A)（1米距离）+3 W 功耗组合。\n"
        "支持 4 档定时；最大档 18 W，整晚约 0.086 元。"
    )
    res = _check({
        "title": "200元档静音桌面循环扇怎么选？岚川 LC-90 参数实解（一档24dB/3W/9档）",
        "summary": "岚川 LC-90 售价 219 元，一档噪声 24 dB(A)。",
        "body": body,
    }, params=_structured_params())
    assert res["passed"] is True, res["errors"]
    assert res["notes"]  # 预算/电费估算仍为 notes
    # 24 dB 绑定一档条件，56 dB 绑定最大档条件
    n24 = [v for v in res["verified_claims"] if v["value"] == "24"][0]
    n56 = [v for v in res["verified_claims"] if v["value"] == "56"][0]
    assert n24["test_conditions"] == "一档，距风扇1米处"
    assert n56["test_conditions"] == "最大档，距风扇1米处"
    assert any(f["claim"] == "可拆洗" for f in res["feature_claims_verified"])
    # 未出现「遥控」正面宣称
    assert not any("遥控" in e for e in res["errors"])


def test_self_invented_thresholds_still_blocked_in_structured_article():
    """自创阈值（≤26 dB、≤5 W 等）仍是阻断错误，不能被清理误报时放过。"""
    res = _check({
        "title": "岚川 LC-90 参数解读",
        "body": "认准这 4 个硬指标：\n1. 一档噪声 ≤26 dB(A)（1米）——静音底线；\n2. 一档功率 ≤5 W——节能关键。",
    }, params=_structured_params())
    assert res["passed"] is False
    errs = "；".join(res["errors"])
    assert "26 dB" in errs and "5 W" in errs


def test_negated_remote_and_ad_phrase_not_false_positive():
    """「不遥控 / 无遥控」不当作正面宣称遥控；「不是最便宜」不当作极限词宣称。"""
    art = {"title": "美的AB12参数解读", "body": "美的AB12不遥控、无遥控，操作全靠机身按键；这个价格不是最便宜，但参数透明。"}
    res = _check(art, params=_params())
    assert res["passed"] is True, res["errors"]
    assert not any("遥控" in e for e in res["errors"])
    comp = content_writer.compliance_scan(_product(_params()), art, res, [_Q()])
    assert "最便宜" not in (comp.get("ad_law_hits") or [])


def test_friend_laishuo_not_flagged_as_testimonial():
    """「对中老年朋友来说」是常用转折，不是虚构他人证言；「室友说」仍要提醒。"""
    res = _check({"title": "美的AB12", "body": "额定功率15W。对中老年朋友来说，操作简单。"})
    assert res["passed"] is True
    assert not any(("室友" in w or "他人评价" in w or "证言" in w) for w in res["warnings"])
    res2 = _check({"title": "美的AB12", "body": "额定功率15W。室友说这风扇很安静。"})
    assert res2["passed"] is False
    assert any(("室友" in w or "证言" in w) for w in res2["errors"] + res2["warnings"])


# ---------- v0.7.2 批量生成实测暴露的核验误报回归 ----------

def _batch_like_params():
    return [
        {"key": "售价", "value": "219", "unit": "元"},
        {"key": "噪声", "value": "24", "unit": "dB", "test_conditions": "一档，距风扇1米处"},
        {"key": "噪声", "value": "56", "unit": "dB", "test_conditions": "最大档，距风扇1米处"},
        {"key": "功率", "value": "3", "unit": "W", "test_conditions": "一档"},
        {"key": "功率", "value": "18", "unit": "W", "test_conditions": "最大档"},
        {"key": "风量", "value": "15", "unit": "m³/min", "test_conditions": "最大档"},
        {"key": "尺寸", "value": "230×230×320", "unit": "mm"},
        {"key": "风速档位", "value": "9", "unit": "档"},
        {"key": "便携", "value": "机身带提手，净重 1.2 kg", "category": "核心卖点"},
        {"key": "电机类型", "value": "直流无刷电机", "category": "技术参数"},
    ]


def test_feature_claim_missing_context_and_category_comparison_not_flagged():
    """「未标注能效等级 / 缺失项：能效等级」等否定/缺失语境，以及「优于传统交流电机」品类对比，不算宣称；正面宣称仍拦截。"""
    body = ("官方参数未标注能效等级，建议向客服确认是否具备一级能效；缺失项：能效等级、第三方分贝验证。"
            "直流无刷电机更省电，优于传统交流电机。")
    res = _check({"title": "美的AB12参数解读", "body": body}, params=_batch_like_params())
    assert res["passed"] is True, res["errors"]
    bad = _check({"title": "美的AB12参数解读", "body": "本机支持一级能效，采用交流电机。"}, params=_batch_like_params())
    assert bad["passed"] is False
    errs = "；".join(bad["errors"])
    assert "一级能效" in errs and "交流电机" in errs


def test_hypothetical_threshold_negation_skipped():
    """「不假设 ≤30 dB 才算静音」是否定/假设语境，30 dB 不作为商品参数声明（记 note）。"""
    res = _check({"title": "美的AB12", "body": "不假设「≤30 dB 才算静音」，本品一档噪声 24 dB(A)（一档，距风扇1米处）。"},
                 params=_batch_like_params())
    assert res["passed"] is True, res["errors"]
    assert any("30 dB" in n for n in res["notes"])


def test_dimension_components_max_airflow_condition_and_factlist_substring():
    """尺寸分量（230 mm 底座 + 320 mm 高度）可核验；「9档…和 15 m³/min 最大风量」条件=最大档；事实清单值子串可绑定。"""
    body = ("• 空间友好：230 mm 见方底座 + 320 mm 高度。\n"
            "9 档精细调节和 15 m³/min 最大风量。\n"
            "• 便携设计：机身带提手。")
    raw = {"title": "美的AB12", "body": body, "facts_used": [{"key": "便携设计", "value": "机身带提手"}]}
    res = _check(raw, params=_batch_like_params())
    assert res["passed"] is True, res["errors"]
    air = [v for v in res["verified_claims"] if v["key"] == "风量"]
    assert air and air[0]["test_conditions"] == "最大档"
    assert any(f["key"] == "便携设计" and f["verified"] for f in res["facts_used"])


def test_compliance_family_daigou_is_not_platform_risk():
    """「子女代购 / 给父母代购」是家庭购买场景，不算平台引流的「代购」；提供代购服务仍命中。"""
    p = _product(_batch_like_params())
    art = {"title": "中老年适用分析", "summary": "", "body": "机身轻便，适合中老年自用或子女代购。"}
    res = content_writer.validate_article(p, art, [_Q()])
    comp = content_writer.compliance_scan(p, art, res, [_Q()])
    assert not any("代购" in json.dumps(i, ensure_ascii=False) for i in comp.get("issues", []))
    art2 = {"title": "x", "summary": "", "body": "需要代购服务请联系我。"}
    res2 = content_writer.validate_article(p, art2, [_Q()])
    comp2 = content_writer.compliance_scan(p, art2, res2, [_Q()])
    assert any("代购" in json.dumps(i, ensure_ascii=False) for i in comp2.get("issues", []))
