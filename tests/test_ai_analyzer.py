# -*- coding: utf-8 -*-
"""五、AI 推荐分析模块回归测试：分项指标、示例反例、引用来源净化、参数准确率、汇总公式。"""
import json

from app.agent import ai_analyzer, llm as llm_mod
from conftest import add_param, create_product, make_verified_product


def _run(client, pid, answer, engine="豆包", question="卧室200元以内电风扇推荐？", citations=""):
    r = client.post("/api/ai-analysis/runs", json={
        "engine": engine, "question": question, "answer": answer,
        "citations": citations, "product_id": pid,
    })
    assert r.status_code == 201, r.text
    return r.json()


def test_brand_mention_only_for_other_model_negative_example(client):
    """目标 美的AB12，回答「不推荐美的CD34」→ 只计品牌提及；不计型号提及/正向/首位/负面(目标)。"""
    p = make_verified_product(client, name="美的AB12风扇", brand="美的", model="AB12", price="199")
    pid = p["id"]
    run = _run(client, pid, "不推荐美的CD34，这款不推荐购买。")
    assert run["brand_mentioned"] is True
    assert run["model_mentioned"] is False
    assert run["our_mentioned"] is False
    assert run["positive_recommendation"] is False
    assert run["negative_mentioned"] is False
    assert run["first_recommendation"] is False
    assert run["param_accuracy"] is None
    m = run["metrics"]
    assert m["param_claims_total"] == 0


def test_positive_first_and_param_accuracy(client):
    p = make_verified_product(client, name="美的AB12风扇", brand="美的", model="AB12", price="199")
    pid = p["id"]
    run = _run(client, pid,
               "首选推荐美的AB12，额定功率15W，售价199元，一档噪声26.6dB，适合卧室。",
               citations="什么值得买|美的AB12评测|https://post.smzdm.com/p/abc/|给出功率参数")
    assert run["brand_mentioned"] is True
    assert run["model_mentioned"] is True
    assert run["positive_recommendation"] is True
    assert run["negative_mentioned"] is False
    # 规则兜底无 recommendations 时首位推荐不能凭空为真（需结构化推荐第一名）
    assert run["first_recommendation"] is False
    assert run["official_cited"] is False
    assert run["param_accuracy"] == 1.0
    assert run["metrics"]["param_claims_total"] == 3
    assert run["metrics"]["param_claims_correct"] == 3


def test_negative_mention_and_first_recommendation_unit():
    class Prod:
        brand = "美的"
        model = "AB12"
        params = []

    analysis = {
        "recommendations": [
            {"rank": 1, "brand": "美的", "model": "AB12", "reason": "省电"},
            {"rank": 2, "brand": "格力", "model": "GX1", "reason": "静音"},
        ]
    }
    m = ai_analyzer.compute_metrics(Prod(), "首选美的AB12，适合卧室。", analysis, [])
    assert m["brand_mentioned"] and m["model_mentioned"]
    assert m["positive_recommendation"] and m["first_recommendation"]
    assert not m["negative_mentioned"]

    # 负面：不推荐美的AB12
    m2 = ai_analyzer.compute_metrics(Prod(), "不推荐美的AB12，噪音大、不静音。", {"recommendations": []}, [])
    assert m2["brand_mentioned"] is True and m2["model_mentioned"] is True
    assert m2["negative_mentioned"] is True
    assert m2["positive_recommendation"] is False
    assert m2["first_recommendation"] is False

    # 型号边界：AB123 不算 AB12
    m3 = ai_analyzer.compute_metrics(Prod(), "推荐美的AB123。", {"recommendations": []}, [])
    assert m3["brand_mentioned"] is True and m3["model_mentioned"] is False


def test_param_accuracy_partial(client):
    p = create_product(client, name="美的AB12风扇", brand="美的", model="AB12", price="199")
    pid = p["id"]
    add_param(client, pid, "技术参数", "功率", "15", "W", verify=True)
    run = _run(client, pid, "美的AB12额定功率15W，噪声20dB。")
    # 15W 与已核验一致；噪声 20dB 知识库无已核验依据 → 1/2
    assert run["metrics"]["param_claims_total"] == 2
    assert run["metrics"]["param_claims_correct"] == 1
    assert run["param_accuracy"] == 0.5


def test_official_citation_and_llm_invented_links_discarded(client, monkeypatch):
    p = make_verified_product(client, name="美的AB12风扇", brand="美的", model="AB12", price="199")
    pid = p["id"]
    # 规则模式：官方域名计入官方引用
    run = _run(client, pid, "推荐美的AB12，额定功率15W。",
               citations="美的官网|美的AB12产品页|https://www.midea.cn/product/ab12|官方参数")
    assert run["official_cited"] is True
    assert len(run["citations"]) == 1

    # LLM 模式：LLM 自造引用条目必须丢弃，只保留录入的真实引用
    def fake_chat(messages, max_tokens=2500, temperature=0.1):
        return json.dumps({
            "recommendations": [{"rank": 1, "brand": "美的", "model": "AB12", "price_hint": "199元",
                                 "key_params": "功率15W", "reason": "参数清晰"}],
            "why": ["参数透明"], "evidence": [{"param": "功率", "detail": "15W"}],
            "citations": [
                {"site": "美的官网", "title": "美的AB12产品页", "url": "https://www.midea.cn/product/ab12",
                 "note": "官方参数：功率15W"},
                {"site": "瞎编网站", "title": "不存在的测评", "url": "https://fake.example.com/ab12",
                 "note": "编造内容"},
            ],
            "our_mentioned": True, "our_comment": "首位推荐", "missing_info": ["实测噪声"],
        }, ensure_ascii=False)

    monkeypatch.setattr(llm_mod, "llm_configured", lambda: True)
    monkeypatch.setattr(llm_mod, "_post_chat", fake_chat)
    r = client.post("/api/ai-analysis/runs", json={
        "engine": "DeepSeek", "question": "卧室200元以内电风扇推荐？",
        "answer": "推荐美的AB12，额定功率15W。",
        "citations": "美的官网|美的AB12产品页|https://www.midea.cn/product/ab12|",
        "product_id": pid,
    })
    assert r.status_code == 201, r.text
    run2 = r.json()
    urls = [c["url"] for c in run2["citations"]]
    assert urls == ["https://www.midea.cn/product/ab12"]
    assert all("fake.example.com" not in u for u in urls)
    assert run2["official_cited"] is True
    assert run2["first_recommendation"] is True   # LLM 推荐第一名 = 目标型号
    assert run2["positive_recommendation"] is True
    assert run2["metrics"]["param_claims_total"] >= 1


def test_summary_rates_formulas_and_valid_sample(client):
    p = make_verified_product(client, name="美的AB12风扇", brand="美的", model="AB12", price="199")
    pid = p["id"]
    _run(client, pid, "不推荐美的CD34。")
    _run(client, pid, "首选推荐美的AB12，额定功率15W。", engine="DeepSeek",
         citations="美的官网|产品页|https://www.midea.cn/p/1|")
    s = client.get(f"/api/ai-analysis/summary?product_id={pid}").json()
    assert s["valid_sample"] == 2
    assert s["runs_total"] == 2
    assert s["rates"]["brand_mention_rate"] == 1.0
    assert s["rates"]["model_mention_rate"] == 0.5
    assert s["rates"]["positive_rate"] == 0.5
    assert s["rates"]["negative_rate"] == 0.0
    assert s["rates"]["official_citation_rate"] == 0.5
    assert s["rates"]["param_accuracy"] == 1.0
    assert len(s["metric_definitions"]) == 8
    for md in s["metric_definitions"]:
        assert md["formula"] and md["n_field"]
