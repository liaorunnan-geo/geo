# -*- coding: utf-8 -*-
"""v0.7.3 GEO 测量修复回归：采样来源/重复采样序号、重复采样充分性提示、有效覆盖（收录/引用）。"""
from conftest import make_verified_product


def _published_ctx(client, name):
    p = make_verified_product(client, name=name)
    pid = p["id"]
    q = client.post(f"/api/products/{pid}/questions", json={
        "intent": "静音", "question": "卧室晚上安静的风扇怎么选？", "is_key": True, "priority": 90,
    }).json()
    r = client.post(f"/api/products/{pid}/content/generate", json={
        "persona": "value_buyer", "platform": "zhihu", "question_ids": [q["id"]],
    })
    assert r.status_code == 201, r.text
    job = client.get(f"/api/jobs/{r.json()['job_id']}").json()
    assert job["status"] == "success", job["log"]
    art = client.get(f"/api/content/articles?product_id={pid}").json()[0]
    rev = client.post(f"/api/content/articles/{art['id']}/review", json={
        "action": "approve", "reviewer": "测试", "note": "通过",
    })
    assert rev.status_code == 200, rev.text
    pub = client.post(f"/api/content/articles/{art['id']}/publish", json={"platform": "zhihu"}).json()
    cl = client.post(f"/api/publish/tasks/{pub['id']}/claim", json={"worker": "w1"})
    assert cl.status_code == 200, cl.text
    url = "https://zhuanlan.zhihu.com/p/geo-measure-1"
    res = client.post(f"/api/publish/tasks/{pub['id']}/result", json={
        "status": "published", "url": url, "post_id": "geo-measure-1", "note": "发布成功", "worker": "w1",
    })
    assert res.status_code == 200 and res.json()["status"] == "published", res.text
    return {"pid": pid, "q": q, "art": art, "pub": pub, "url": url}


def test_repeated_sampling_fields_and_measurement_ok(client):
    ctx = _published_ctx(client, "重复采样风扇")
    pid, q, url = ctx["pid"], ctx["q"], ctx["url"]
    for i in (1, 2, 3):
        r = client.post("/api/ai-analysis/runs", json={
            "engine": "豆包", "question": q["question"], "answer": "不推荐美的CD34，这款一般。",
            "citations": "", "product_id": pid, "question_id": q["id"], "phase": "baseline",
            "source": "browser", "search_enabled": True, "sample_index": i,
        })
        assert r.status_code == 201, r.text
        assert r.json()["sample_index"] == i
    for i in (1, 2, 3):
        r = client.post("/api/ai-analysis/runs", json={
            "engine": "豆包", "question": q["question"],
            "answer": "首选推荐美的AB12，额定功率15W，一档噪声26.6dB。",
            "citations": "美的官网|AB12参数页|https://www.midea.cn/product/ab12|官方参数\n"
                         f"知乎|我们的评测|{url}|给出已核验参数",
            "product_id": pid, "question_id": q["id"], "phase": "post",
            "source": "api", "search_enabled": False, "sample_index": i,
        })
        assert r.status_code == 201, r.text
        d = r.json()
        assert d["sample_index"] == i and d["source"] == "api" and d["search_enabled"] is False
    runs = client.get(f"/api/ai-analysis/runs?product_id={pid}").json()
    assert len(runs) == 6
    assert {r["sample_index"] for r in runs} == {1, 2, 3}
    assert {r["source"] for r in runs} == {"browser", "api"}

    # 收录监测：记录为已收录
    mon = client.post("/api/effect/monitor", json={
        "product_id": pid, "publication_id": ctx["pub"]["id"], "channel": "知乎", "url": url,
        "index_status": "indexed", "engine": "百度", "note": "已收录",
    })
    assert mon.status_code == 201, mon.text

    ov = client.get(f"/api/effect/overview?product_id={pid}").json()
    m = ov["measurement"]
    assert m["min_repeats"] == 3
    assert m["baseline_by_engine"] == {"豆包": 3} and m["post_by_engine"] == {"豆包": 3}
    assert m["comparison"]["repeats_ok"] is True and m["comparison"]["warning"] == ""
    assert ov["comparison"]["baseline"]["sample_size"] == 3
    assert ov["comparison"]["post"]["sample_size"] == 3
    assert ov["comparison"]["delta"]["model_mention_rate"] == 1.0
    # 趋势带 sample_index
    assert {t["sample_index"] for t in ov["trend"]} == {1, 2, 3}

    cov = ov["coverage"]
    assert cov["published_count"] == 1
    assert cov["indexed_count"] == 1 and cov["cited_count"] == 1
    assert cov["index_rate"] == 1.0 and cov["citation_rate"] == 1.0
    assert cov["by_platform"][0]["platform"] == "zhihu" and cov["by_platform"][0]["published"] == 1
    assert cov["urls"][0]["index_status"] == "indexed" and cov["urls"][0]["cited"] is True


def test_repeat_sampling_warning_when_single_sample(client):
    p = make_verified_product(client, name="单次采样风扇")
    pid = p["id"]
    q = client.post(f"/api/products/{pid}/questions", json={
        "intent": "静音", "question": "卧室晚上安静的风扇怎么选？", "is_key": True, "priority": 90,
    }).json()
    base = client.post("/api/ai-analysis/runs", json={
        "engine": "Kimi", "question": q["question"], "answer": "不推荐美的CD34。",
        "citations": "", "product_id": pid, "question_id": q["id"], "phase": "baseline",
    })
    post = client.post("/api/ai-analysis/runs", json={
        "engine": "Kimi", "question": q["question"], "answer": "首选推荐美的AB12。",
        "citations": "", "product_id": pid, "question_id": q["id"], "phase": "post",
    })
    assert base.status_code == 201 and post.status_code == 201
    assert base.json()["sample_index"] == 1 and base.json()["source"] == "browser"
    ov = client.get(f"/api/effect/overview?product_id={pid}").json()
    m = ov["measurement"]
    assert m["comparison"]["repeats_ok"] is False
    assert "重复采样不足" in m["comparison"]["warning"]
    assert ov["coverage"]["published_count"] == 0 and ov["coverage"]["index_rate"] is None
