# -*- coding: utf-8 -*-
"""八、模块七 GEO 效果监测与反馈优化回归测试。"""
from conftest import make_verified_product


def _published_article(client):
    p = make_verified_product(client, name="美的AB12效果监测扇")
    pid = p["id"]
    q1 = client.post(f"/api/products/{pid}/questions", json={
        "intent": "静音", "question": "卧室晚上安静的风扇怎么选？", "is_key": True, "priority": 90,
    }).json()
    q2 = client.post(f"/api/products/{pid}/questions", json={
        "intent": "节能", "question": "开一晚上比较省电的风扇有哪些？", "is_key": False, "priority": 70,
    }).json()

    # 发布前基线（不指定 phase → 自动 baseline）
    base = client.post("/api/ai-analysis/runs", json={
        "engine": "豆包", "question": q1["question"], "answer": "不推荐美的CD34，这款一般。",
        "citations": "", "product_id": pid,
    }).json()
    assert base["phase"] == "baseline" and base["question_id"] == q1["id"]

    # 生成 → 审核通过 → 发布成功
    g = client.post(f"/api/products/{pid}/content/generate", json={"persona": "value_buyer", "platform": "zhihu"})
    assert g.status_code == 201, g.text
    job = client.get(f"/api/jobs/{g.json()['job_id']}").json()
    assert job["status"] == "success", job["log"]
    art = client.get(f"/api/content/articles?product_id={pid}").json()[0]
    rev = client.post(f"/api/content/articles/{art['id']}/review", json={
        "action": "approve", "reviewer": "测试审核员", "note": "通过"})
    assert rev.status_code == 200, rev.text
    pub = client.post(f"/api/content/articles/{art['id']}/publish", json={"platform": "zhihu"}).json()
    cl = client.post(f"/api/publish/tasks/{pub['id']}/claim", json={"worker": "w1"})
    assert cl.status_code == 200, cl.text
    url = "https://zhuanlan.zhihu.com/p/777"
    res = client.post(f"/api/publish/tasks/{pub['id']}/result", json={
        "status": "published", "url": url, "post_id": "777", "note": "发布成功", "worker": "w1"})
    assert res.status_code == 200 and res.json()["status"] == "published", res.text

    # 发布后复测（不指定 phase → 自动 post）；引用我方内容 + 官方来源
    post1 = client.post("/api/ai-analysis/runs", json={
        "engine": "豆包", "question": q1["question"],
        "answer": "首选推荐美的AB12，额定功率15W，一档噪声26.6dB。",
        "citations": f"美的官网|AB12参数页|https://www.midea.cn/product/ab12|官方参数\n"
                     f"知乎|我们的评测|{url}|给出已核验参数",
        "product_id": pid,
    }).json()
    assert post1["phase"] == "post"
    assert post1["content_cited"] is True
    assert post1["official_cited"] is True
    assert post1["model_mentioned"] is True and post1["positive_recommendation"] is True

    # 不同问题（q2）的发布后回答：不应进入「同一问题集」对比，但计入发布后总体
    post2 = client.post("/api/ai-analysis/runs", json={
        "engine": "DeepSeek", "question": q2["question"], "answer": "这类风扇可以考虑。",
        "citations": "", "product_id": pid, "question_id": q2["id"], "phase": "post",
    }).json()
    assert post2["question_id"] == q2["id"] and post2["phase"] == "post"
    return {"pid": pid, "q1": q1, "q2": q2, "pub": pub, "url": url,
            "base_id": base["id"], "post1_id": post1["id"]}


def test_effect_overview_before_after_same_question_set(client):
    ctx = _published_article(client)
    pid = ctx["pid"]
    ov = client.get(f"/api/effect/overview?product_id={pid}").json()
    assert len(ov["metric_definitions"]) == 8
    for md in ov["metric_definitions"]:
        assert md["formula"] and md["n_field"]

    # 总体：基线 1 条、发布后 2 条（q1 + q2）
    assert ov["baseline"]["sample_size"] == 1
    assert ov["post"]["sample_size"] == 2
    assert ov["baseline"]["rates"]["model_mention_rate"] == 0.0
    assert ov["baseline"]["rates"]["positive_rate"] == 0.0
    # 同问题集交集只有 q1 → 对比样本各 1 条
    comp = ov["comparison"]
    assert comp["available"] is True
    assert comp["matched_question_count"] == 1
    assert comp["baseline"]["sample_size"] == 1
    assert comp["post"]["sample_size"] == 1
    assert comp["post"]["rates"]["model_mention_rate"] == 1.0
    assert comp["delta"]["model_mention_rate"] == 1.0
    assert comp["delta"]["positive_rate"] == 1.0
    assert comp["delta"]["content_citation_rate"] == 1.0
    assert comp["delta"]["official_citation_rate"] == 1.0
    assert comp["delta"]["brand_mention_rate"] == 0.0
    # 参数准确率：基线无参数陈述（None），发布后 q1 为 1.0
    assert comp["baseline"]["param_accuracy"] is None
    assert comp["post"]["param_accuracy"] == 1.0
    assert comp["post"]["param_claims_total"] == 2

    # 趋势记录
    assert len(ov["trend"]) == 3
    assert {t["phase"] for t in ov["trend"]} == {"baseline", "post"}
    assert any(t["metrics"]["content_cited"] for t in ov["trend"])
    assert ov["cutoff"]  # 发布时点


def test_effect_overview_filters(client):
    ctx = _published_article(client)
    pid = ctx["pid"]
    # 按 AI 平台
    kimi = client.get(f"/api/effect/overview?product_id={pid}&engine=Kimi").json()
    assert kimi["baseline"]["sample_size"] == 0 and kimi["post"]["sample_size"] == 0
    assert kimi["comparison"]["available"] is False
    ds = client.get(f"/api/effect/overview?product_id={pid}&engine=DeepSeek").json()
    assert ds["baseline"]["sample_size"] == 0 and ds["post"]["sample_size"] == 1

    # 按问题
    q2 = client.get(f"/api/effect/overview?product_id={pid}&question_id={ctx['q2']['id']}").json()
    assert q2["post"]["sample_size"] == 1 and q2["baseline"]["sample_size"] == 0
    assert q2["comparison"]["available"] is False

    # 按发布时间（全部在 2000~2999 之间；未来日期之外无样本）
    in_range = client.get(f"/api/effect/overview?product_id={pid}&date_from=2000-01-01&date_to=2999-12-31").json()
    assert in_range["baseline"]["sample_size"] == 1 and in_range["post"]["sample_size"] == 2
    out_range = client.get(f"/api/effect/overview?product_id={pid}&date_to=2000-01-02").json()
    assert out_range["baseline"]["sample_size"] == 0 and out_range["post"]["sample_size"] == 0

    # 按渠道 / 发布任务
    ch = client.get(f"/api/effect/overview?product_id={pid}&channel=zhihu").json()
    assert ch["post"]["sample_size"] == 2 and ch["comparison"]["available"] is True
    by_pub = client.get(f"/api/effect/overview?product_id={pid}&publication_id={ctx['pub']['id']}").json()
    assert by_pub["post"]["sample_size"] == 2 and by_pub["comparison"]["available"] is True
    # 可用筛选项
    av = by_pub["available"]
    assert "豆包" in av["engines"] and "DeepSeek" in av["engines"]
    assert len(av["questions"]) >= 2
    assert any(c["key"] == "zhihu" for c in av["channels"])
    assert any(p["id"] == ctx["pub"]["id"] for p in av["publications"])


def test_monitor_records_and_empty_overview(client):
    # 无商品选择时返回指标定义与空结构
    empty = client.get("/api/effect/overview").json()
    assert empty["comparison"]["available"] is False
    assert len(empty["metric_definitions"]) == 8

    ctx = _published_article(client)
    pid = ctx["pid"]
    r = client.post("/api/effect/monitor", json={
        "product_id": pid, "publication_id": ctx["pub"]["id"], "channel": "知乎",
        "url": ctx["url"], "index_status": "indexed", "engine": "百度", "note": "已收录",
    })
    assert r.status_code == 201, r.text
    rec = r.json()
    assert rec["channel"] == "zhihu" and rec["index_status"] == "indexed"
    lst = client.get(f"/api/effect/monitor?product_id={pid}").json()
    assert len(lst) == 1 and lst[0]["id"] == rec["id"]
    assert client.get(f"/api/effect/monitor?product_id={pid}&channel=zhihu").json()[0]["id"] == rec["id"]
    # 校验非法状态
    bad = client.post("/api/effect/monitor", json={
        "product_id": pid, "channel": "zhihu", "index_status": "whatever"})
    assert bad.status_code == 400
    assert client.delete(f"/api/effect/monitor/{rec['id']}").status_code == 204
    assert client.get(f"/api/effect/monitor?product_id={pid}").json() == []
