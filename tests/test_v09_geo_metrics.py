# -*- coding: utf-8 -*-
"""v0.9 GEO 深化：五维内容模板/平台策略/效果拆分/SOV/CI/AI 流量/信源覆盖。"""
import json
from types import SimpleNamespace

from app import templates
from app.agent import content_writer, effect_monitor
from conftest import make_verified_product


def _prod():
    return SimpleNamespace(
        id=1, name="美的AB12风扇", brand="美的", model="AB12", category="电风扇",
        price="199", release_date="",
        params=[SimpleNamespace(id=1, category="技术参数", key="功率", value="15", unit="W",
                                test_conditions="", verified=True, verify_status="verified",
                                source="官网参数页", source_url="", evidence_quote="额定功率15W")],
        evidence=[],
    )


def test_recommend_platforms_follows_intent_dimension():
    assert content_writer.recommend_platforms("student", dimension="comparison")["top"]["key"] == "smzdm"
    assert content_writer.recommend_platforms("student", dimension="scene")["top"]["key"] == "wechat"
    assert content_writer.recommend_platforms("student", dimension="task")["top"]["key"] == "zhihu"
    assert content_writer.recommend_platforms("student", dimension="result")["top"]["key"] == "toutiao"
    assert content_writer.recommend_platforms("student", dimension="emotion")["top"]["key"] == "wechat"
    # 不传 dimension 时保持原冷启动规则
    cold = content_writer.recommend_platforms("value_buyer")
    assert cold["top"]["key"] == "smzdm" and cold["algorithm"].startswith("v0.7")
    dim = content_writer.recommend_platforms("student", dimension="comparison")
    assert dim["dimension"] == "comparison" and dim["dimension_platform_keys"][0] == "smzdm"


def test_five_dimension_prompt_and_rule_article():
    q = SimpleNamespace(id=1, question="宝宝怕热又怕吵，风扇怎么选？", advantage="", intent="静音",
                        intent_dimension="emotion",
                        intent_elements_json=json.dumps({"emotion": ["怕"], "location": ["卧室"]}))
    platform = templates.PLATFORM_MAP["zhihu"]
    prompt = content_writer.build_write_prompt(_prod(), "人群：宝妈", platform, [q], strategy={})
    assert "本次意图词维度" in prompt and "情感与求助" in prompt
    assert "情绪安抚+应急预案" in prompt and "五维写作要求" in prompt
    assert "location=卧室" in prompt and "emotion=怕" in prompt
    assert "__" not in prompt
    raw = content_writer.rule_write(_prod(), {"name": "宝妈", "desc": "有孩子的家庭", "care": "静音、易清洁"},
                                    platform, [q], dimension="emotion")
    assert "宝宝怕热又怕吵，风扇怎么选？" in raw["title"]
    assert "先别着急" in raw["body"] and "联系官方售后" in raw["body"]
    assert "情绪安抚+应急预案" in raw["summary"]
    # 规则文事实核验仍通过
    check = content_writer.validate_article(_prod(), raw, [q])
    assert check["passed"] is True, check["errors"]


def test_generate_auto_platform_by_dimension_and_meta(client):
    p = make_verified_product(client, name="五维平台风扇")
    pid = p["id"]
    client.post(f"/api/products/{pid}/questions", json={
        "intent": "选购", "question": "200 元档静音风扇怎么选？", "intent_dimension": "comparison",
        "is_key": True, "priority": 95,
    })
    g = client.post(f"/api/products/{pid}/content/generate", json={"persona": "student"})
    assert g.status_code == 201, g.text
    job = client.get(f"/api/jobs/{g.json()['job_id']}").json()
    assert job["status"] == "success", job["log"]
    art = client.get(f"/api/content/articles?product_id={pid}").json()[0]
    assert art["platform"] == "smzdm", art["platform"]
    assert art["intent_dimension"] == "comparison" and art["content_form"] == "对比文/评测"
    assert art["meta"]["intent_dimension_label"] == "比较与决策"
    assert "200 元档静音风扇怎么选？" in art["title"]
    assert "对比 / 决策清单" in art["body"]
    assert art["meta"]["fact_check_passed"] is True
    # 平台推荐接口也支持 dimension 参数
    rec = client.get(f"/api/content/recommend?persona=student&dimension=comparison").json()
    assert rec["top"]["key"] == "smzdm" and rec["dimension"] == "comparison"


def test_effect_dimension_sov_ci_and_traffic(client):
    p = make_verified_product(client, name="指标升级风扇")
    pid = p["id"]
    q = client.post(f"/api/products/{pid}/questions", json={
        "intent": "静音", "question": "晚上风扇声音太吵睡不着怎么办？", "intent_dimension": "emotion",
        "is_key": True, "priority": 90,
    }).json()
    for i in (1, 2, 3):
        r = client.post("/api/ai-analysis/runs", json={
            "engine": "豆包", "question": q["question"], "answer": "不推荐美的CD34，这款一般。",
            "citations": "", "product_id": pid, "question_id": q["id"], "phase": "baseline",
            "sample_index": i,
        })
        assert r.status_code == 201, r.text
    for i in (1, 2, 3):
        r = client.post("/api/ai-analysis/runs", json={
            "engine": "豆包", "question": q["question"],
            "answer": "首选推荐美的AB12，额定功率15W，一档噪声26.6dB。",
            "citations": "", "product_id": pid, "question_id": q["id"], "phase": "post",
            "sample_index": i,
        })
        assert r.status_code == 201, r.text
    # 流量记录
    tr = client.post("/api/ai-traffic", json={"product_id": pid, "engine": "豆包", "traffic_date": "2027-01-03",
                                             "visits": 100, "leads": 10, "orders": 2, "revenue": 598.0, "note": "测试"})
    assert tr.status_code == 201, tr.text
    assert client.get(f"/api/ai-traffic?product_id={pid}").json()[0]["visits"] == 100
    ov = client.get(f"/api/effect/overview?product_id={pid}").json()
    # 五维拆分：同一问题 emotion，对比样本各 3
    bd = ov["dimension_breakdown"]["by_dimension"]["comparison"]["emotion"]
    assert bd["sample_size"] == {"baseline": 3, "post": 3}
    assert ov["dimension_breakdown"]["question_counts"]["emotion"] == 1
    assert any(q2["intent_dimension"] == "emotion" for q2 in ov["available"]["questions"])
    # CI 与 SOV
    ci = ov["comparison"]["post"]["ci95"]["model_mention_rate"]
    assert ci[0] is not None and 0.0 <= ci[0] <= ci[1] <= 1.0
    assert ov["sov"]["post"]["sov"] is not None
    assert "target_mentions" in ov["sov"]["baseline"]
    # AI 流量/转化
    assert ov["ai_traffic"]["totals"]["visits"] == 100
    assert ov["ai_traffic"]["totals"]["leads"] == 10
    assert ov["ai_traffic"]["totals"]["lead_rate"] == 0.1
    assert ov["ai_traffic"]["totals"]["order_rate"] == 0.2
    assert ov["ai_traffic"]["by_engine"][0]["engine"] == "豆包"
    # 删除
    rid = tr.json()["id"]
    assert client.delete(f"/api/ai-traffic/{rid}").status_code == 204
    assert client.get(f"/api/ai-traffic?product_id={pid}").json() == []
    # 非法日期
    bad = client.post("/api/ai-traffic", json={"product_id": pid, "traffic_date": "2027/01/03"})
    assert bad.status_code == 400


def test_sov_wilson_and_coverage_by_source_type_units():
    def _run(brands, mentioned=False):
        return SimpleNamespace(brands_json=json.dumps(brands, ensure_ascii=False), brand_mentioned=mentioned)

    sov = effect_monitor.compute_sov([_run(["美的", "米家", "格力"], True), _run(["米家"], False)],
                                     SimpleNamespace(brand="美的", model="AB12"))
    assert sov["target_mentions"] == 1 and sov["competitor_mentions"] == 3
    assert sov["sov"] == 0.25 and sov["competitors_top"][0]["name"] == "米家"
    lo, hi = effect_monitor.wilson_interval(5, 10)
    assert 0 < lo < 0.5 < hi < 1
    assert effect_monitor.wilson_interval(0, 0) == [None, None]
    pub = SimpleNamespace(id=1, status="published", url="https://www.midea.cn/product/ab12",
                          platform="official", platform_label="官网", finished_at=None, updated_at=None, created_at=None)
    src = SimpleNamespace(source_type="owned", url="https://www.midea.cn/product/ab12", publication_id=1)
    cov = effect_monitor.compute_coverage([], [pub], [], [src])
    assert cov["published_count"] == 1
    assert cov["by_source_type"][0]["source_type"] == "owned" and cov["by_source_type"][0]["published"] == 1


def test_content_strategy_includes_source_structure_and_dimension(client):
    p = make_verified_product(client, name="策略信源风扇")
    pid = p["id"]
    client.post(f"/api/products/{pid}/questions", json={
        "intent": "选购", "question": "200 元档静音风扇怎么选？", "intent_dimension": "comparison",
        "is_key": True, "priority": 90,
    })
    r = client.post(f"/api/products/{pid}/sources", json={
        "source_type": "owned", "source_kind": "official_site", "name": "官网参数页",
        "url": "https://www.midea.cn/product/ab12",
    })
    assert r.status_code == 201
    st = client.get(f"/api/products/{pid}/content-strategy?persona=student").json()
    assert st["source_structure"]["by_type"]["owned"] == 1
    assert any(g["type"] == "third_party" for g in st["source_structure"]["gaps"])
    assert st["channel_strategy"]["dimension"] == "comparison"
    assert st["channel_strategy"]["top"]["key"] == "smzdm"
    brief = content_writer.format_strategy_brief(st)
    assert "信源结构" in brief and "第三方" in brief
