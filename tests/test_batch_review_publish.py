# -*- coding: utf-8 -*-
"""v0.7.3 批量审核 / 批量发布 / 发布队列 回归测试。"""
from concurrent.futures import ThreadPoolExecutor

from conftest import make_verified_product


def _generate(client, combos, name="批量审核风扇"):
    p = make_verified_product(client, name=name)
    pid = p["id"]
    client.post(f"/api/products/{pid}/questions", json={
        "intent": "静音", "question": "卧室晚上安静的风扇怎么选？", "is_key": True, "priority": 90,
    })
    r = client.post(f"/api/products/{pid}/content/generate-batch", json={
        "combos": combos, "question_ids": [], "split_questions": False,
    })
    assert r.status_code == 201, r.text
    for j in r.json()["jobs"]:
        job = client.get(f"/api/jobs/{j['job_id']}").json()
        assert job["status"] == "success", job["log"]
    arts = client.get(f"/api/content/articles?product_id={pid}").json()
    assert len(arts) == len(combos)
    return p, arts


def _approve(client, aid):
    r = client.post(f"/api/content/articles/{aid}/review", json={
        "action": "approve", "reviewer": "测试审核员", "note": "核对已核验参数",
    })
    assert r.status_code == 200, r.text
    return r.json()


def test_batch_review_approve_blocks_duplicate_title_then_edit_passes(client):
    """批量审核逐篇执行；同商品同平台同质标题第二篇被阻断；差异化标题后可再审。"""
    p, arts = _generate(client, [
        {"persona": "student", "platform": "zhihu"},
        {"persona": "value_buyer", "platform": "zhihu"},
    ], name="同质标题风扇")
    ids = [a["id"] for a in arts]
    assert len(ids) == 2
    r = client.post("/api/content/articles/review-batch", json={
        "article_ids": ids, "action": "approve", "reviewer": "批量审核员", "note": "批量通过",
    })
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total"] == 2 and data["succeeded"] == 1 and data["failed"] == 1
    oks = [x for x in data["results"] if x["ok"]]
    bads = [x for x in data["results"] if not x["ok"]]
    assert oks and oks[0]["status"] == "approved"
    assert bads and ("相似" in bads[0]["error"] or "同质" in bads[0]["error"])
    # 未通过的那篇保持待审核；改标题（版本+1、重检）后可单独通过
    bad_id = bads[0]["article_id"]
    bad_art = client.get(f"/api/content/articles/{bad_id}").json()
    assert bad_art["status"] == "pending_review"
    patch = client.patch(f"/api/content/articles/{bad_id}", json={
        "title": f"学生党宿舍静音风扇怎么选？美的AB12 参数与适用场景全解（{bad_id}）",
    })
    assert patch.status_code == 200 and patch.json()["version"] == 2, patch.text
    ok2 = _approve(client, bad_id)
    assert ok2["status"] == "approved" and ok2["approved_version"] == 2


def test_batch_review_reject_requires_note_and_results_are_per_article(client):
    p, arts = _generate(client, [
        {"persona": "student", "platform": "zhihu"},
        {"persona": "student", "platform": "toutiao"},
    ], name="批量驳回风扇")
    ids = [a["id"] for a in arts]
    r = client.post("/api/content/articles/review-batch", json={
        "article_ids": ids, "action": "reject", "reviewer": "审查员", "note": "",
    })
    assert r.status_code == 400 and "驳回" in r.json()["detail"]
    r = client.post("/api/content/articles/review-batch", json={
        "article_ids": ids + [999999], "action": "reject", "reviewer": "审查员", "note": "参数表述需复核",
    })
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total"] == 3 and data["succeeded"] == 2 and data["failed"] == 1
    assert any((not x["ok"]) and "不存在" in x["error"] for x in data["results"])
    for aid in ids:
        assert client.get(f"/api/content/articles/{aid}").json()["status"] == "rejected"


def test_batch_publish_creates_tasks_and_queue_is_fifo_per_platform_serial(client):
    """批量建任务 → 队列 FIFO 领取 → 同平台串行（其他平台可先走）→ 回填后继续领下一个。"""
    p1, a1 = _generate(client, [
        {"persona": "student", "platform": "zhihu"},
        {"persona": "student", "platform": "toutiao"},
    ], name="队列风扇一")
    for a in a1:
        _approve(client, a["id"])
    # 另一商品的一篇知乎，制造同平台排队
    p2, a2 = _generate(client, [{"persona": "student", "platform": "zhihu"}], name="队列风扇二")
    _approve(client, a2[0]["id"])

    zh1 = next(a for a in a1 if a["platform"] == "zhihu")
    tt1 = next(a for a in a1 if a["platform"] == "toutiao")
    ids = [zh1["id"], tt1["id"], a2[0]["id"]]
    r = client.post("/api/publish/tasks/batch", json={"article_ids": ids, "account": "批量发布测试"})
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["total"] == 3 and data["created"] == 3 and data["failed"] == 0, data
    tasks = [x["task"] for x in data["tasks"]]
    t_zhihu1, t_toutiao, t_zhihu2 = tasks[0], tasks[1], tasks[2]
    assert t_zhihu1["platform"] == "zhihu" and t_toutiao["platform"] == "toutiao"
    assert all(t["status"] == "queued" for t in tasks)

    # 重复批量发布：按幂等键返回同一批任务，不重复建任务
    r2 = client.post("/api/publish/tasks/batch", json={"article_ids": ids})
    assert r2.status_code == 201 and r2.json()["failed"] == 0
    assert sorted(x["task"]["id"] for x in r2.json()["tasks"]) == sorted(t["id"] for t in tasks)
    assert len(client.get("/api/publish/tasks").json()) == 3

    q = client.get("/api/publish/queue").json()
    assert q["total_queued"] == 3
    assert [x["id"] for x in q["queued"]] == [t_zhihu1["id"], t_toutiao["id"], t_zhihu2["id"]]

    # 第 1 个：知乎 T1
    n1 = client.post("/api/publish/queue/next", json={"worker": "queue-w1"}).json()
    assert n1["task"]["id"] == t_zhihu1["id"] and n1["task"]["status"] == "processing"
    assert n1["queue_remaining"] == 2
    # 第 2 个：同为知乎的 T3 被同平台串行挡住，领取到头条 T2
    n2 = client.post("/api/publish/queue/next", json={"worker": "queue-w2"}).json()
    assert n2["task"]["id"] == t_toutiao["id"]
    # 第 3 个：知乎 T1 与头条 T2 都在 processing → 无任务可领
    n3 = client.post("/api/publish/queue/next", json={"worker": "queue-w3"}).json()
    assert n3["task"] is None and n3["queue_remaining"] == 1
    # 回填 T1 已发布后，T3 才可领取
    res = client.post(f"/api/publish/tasks/{t_zhihu1['id']}/result", json={
        "status": "published", "url": "https://zhuanlan.zhihu.com/p/queue-1", "post_id": "queue-1",
        "note": "发布成功", "worker": "queue-w1",
    })
    assert res.status_code == 200 and res.json()["status"] == "published"
    n4 = client.post("/api/publish/queue/next", json={"worker": "queue-w4"}).json()
    assert n4["task"]["id"] == t_zhihu2["id"]


def test_batch_publish_rejects_pending_and_disabled_platform(client):
    p, arts = _generate(client, [{"persona": "student", "platform": "zhihu"}], name="待审不可发风扇")
    aid = arts[0]["id"]
    r = client.post("/api/publish/tasks/batch", json={"article_ids": [aid]})
    assert r.status_code == 201 and r.json()["created"] == 0
    assert "人工审核" in r.json()["tasks"][0]["error"]
    # 禁用平台统一指定 → 400
    bad = client.post("/api/publish/tasks/batch", json={"article_ids": [aid], "platform": "xiaohongshu"})
    assert bad.status_code == 400 and "停用" in bad.json()["detail"]


def test_queue_next_concurrent_only_one_claims_same_platform(client):
    """并发领取：同一平台同时只允许 1 个 processing，两个并发请求只有一个拿到任务。"""
    _, a1 = _generate(client, [{"persona": "student", "platform": "zhihu"}], name="并发队列一")
    _, a2 = _generate(client, [{"persona": "student", "platform": "zhihu"}], name="并发队列二")
    _approve(client, a1[0]["id"])
    _approve(client, a2[0]["id"])
    r = client.post("/api/publish/tasks/batch", json={"article_ids": [a1[0]["id"], a2[0]["id"]]})
    assert r.status_code == 201 and r.json()["created"] == 2

    def call(i):
        return client.post("/api/publish/queue/next", json={"worker": f"pw-{i}"})

    with ThreadPoolExecutor(max_workers=2) as ex:
        rs = list(ex.map(call, [1, 2]))
    assert all(x.status_code == 200 for x in rs), [(x.status_code, x.text) for x in rs]
    claimed = [x.json()["task"] for x in rs if x.json().get("task")]
    assert len(claimed) == 1, [x.json() for x in rs]
    tasks = client.get("/api/publish/tasks").json()
    assert sum(1 for t in tasks if t["status"] == "processing") == 1
    assert sum(1 for t in tasks if t["status"] == "queued") == 1
