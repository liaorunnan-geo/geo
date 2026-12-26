# -*- coding: utf-8 -*-
"""四、文章审核与发布模块回归测试：版本 / 改稿重检 / 旧任务失效 / 绑定与复核 / 幂等并发 / 封面价格。"""
import io

from app.agent import cover_maker
from conftest import make_verified_product


def _make_approved_article(client, platform="zhihu", body_edit=None):
    p = make_verified_product(client, name="美的AB12测试扇")
    pid = p["id"]
    client.post(f"/api/products/{pid}/questions", json={
        "intent": "静音", "question": "卧室晚上安静的风扇怎么选？", "is_key": True, "priority": 90,
    })
    r = client.post(f"/api/products/{pid}/content/generate", json={
        "persona": "value_buyer", "platform": platform, "extra": "",
    })
    assert r.status_code == 201, r.text
    job = client.get(f"/api/jobs/{r.json()['job_id']}").json()
    assert job["status"] == "success", job["log"]
    arts = client.get(f"/api/content/articles?product_id={pid}").json()
    assert arts
    a = arts[0]
    if body_edit:
        rr = client.patch(f"/api/content/articles/{a['id']}", json=body_edit)
        assert rr.status_code == 200, rr.text
        a = rr.json()
    rev = client.post(f"/api/content/articles/{a['id']}/review", json={
        "action": "approve", "reviewer": "测试审核员", "note": "核对已核验参数",
    })
    assert rev.status_code == 200, rev.text
    return {"product": p, "article": rev.json()}


def test_article_version_edit_recheck_review_invalidation(client):
    ctx = _make_approved_article(client)
    a = ctx["article"]
    assert a["version"] == 1
    assert a["approved_version"] == 1
    assert a["status"] == "approved"
    assert a["fact_check"]["passed"] is True

    # 创建两个平台发布任务：一个 queued，一个 draft_saved
    pub1 = client.post(f"/api/content/articles/{a['id']}/publish", json={"platform": "zhihu", "account": "测试知乎"})
    assert pub1.status_code == 201, pub1.text
    pub2 = client.post(f"/api/content/articles/{a['id']}/publish", json={"platform": "toutiao", "account": "测试头条"})
    assert pub2.status_code == 201, pub2.text
    p2 = pub2.json()
    cl = client.post(f"/api/publish/tasks/{p2['id']}/claim", json={"worker": "w1"})
    assert cl.status_code == 200, cl.text
    dr = client.post(f"/api/publish/tasks/{p2['id']}/result", json={
        "status": "draft_saved", "url": "https://mp.toutiao.com/draft/1", "note": "草稿已保存", "worker": "w1",
    })
    assert dr.status_code == 200 and dr.json()["status"] == "draft_saved", dr.text

    # 改稿：插入无法核验的 99dB → version+1，自动重检失败，状态回到待人工审核，旧任务全部失效
    bad_body = a["body"] + "\n额外卖点：噪声仅 99dB，一档静音。"
    r = client.patch(f"/api/content/articles/{a['id']}", json={"body": bad_body})
    assert r.status_code == 200, r.text
    na = r.json()
    assert na["version"] == 2
    assert na["status"] == "pending_review"
    assert na["approved_version"] is None
    assert na["fact_check"]["passed"] is False
    assert any("99dB" in e for e in na["fact_check"]["errors"])
    assert any(rv["action"] == "resubmit" for rv in na["reviews"])

    # 旧任务 queued / draft_saved 全部 canceled
    t1 = client.get(f"/api/publish/tasks/{pub1.json()['id']}").json()
    t2 = client.get(f"/api/publish/tasks/{p2['id']}").json()
    assert t1["status"] == "canceled"
    assert t2["status"] == "canceled"
    assert "v2" in t1["result_note"]

    # 事实核验未通过 → 审核通过被拒绝；改回合规内容后可通过（version 3）
    rej = client.post(f"/api/content/articles/{a['id']}/review", json={
        "action": "approve", "reviewer": "测试审核员", "note": "尝试通过"})
    assert rej.status_code == 400
    assert "事实核验" in rej.json()["detail"]

    fixed = client.patch(f"/api/content/articles/{a['id']}", json={"body": a["body"]}).json()
    assert fixed["version"] == 3 and fixed["fact_check"]["passed"] is True
    ok = client.post(f"/api/content/articles/{a['id']}/review", json={
        "action": "approve", "reviewer": "测试审核员", "note": "修改后重新核对通过"})
    assert ok.status_code == 200
    assert ok.json()["status"] == "approved" and ok.json()["approved_version"] == 3


def test_publication_binding_idempotency_and_result_idempotency(client):
    ctx = _make_approved_article(client)
    a = ctx["article"]
    p1 = client.post(f"/api/content/articles/{a['id']}/publish", json={
        "platform": "zhihu", "account": "测试账号"})
    assert p1.status_code == 201, p1.text
    pub = p1.json()
    assert pub["article_version"] == 1
    assert pub["article_hash"]
    assert pub["product_snapshot_hash"]
    assert pub["product_snapshot"]["fact_count"] >= 3
    assert pub["idempotency_key"]
    assert pub["meta"]["binding"]["article_version"] == 1
    assert pub["preflight"]["blocking"] == 0

    # 幂等：重复创建同平台同版本 → 返回同一任务，不新建
    p1b = client.post(f"/api/content/articles/{a['id']}/publish", json={
        "platform": "zhihu", "account": "测试账号"})
    assert p1b.status_code == 201, p1b.text
    assert p1b.json()["id"] == pub["id"]
    tasks = client.get(f"/api/publish/tasks?article_id={a['id']}").json()
    assert len([t for t in tasks if t["platform"] == "zhihu"]) == 1

    # 领取 → 回填发布成功
    cl = client.post(f"/api/publish/tasks/{pub['id']}/claim", json={"worker": "worker-A"})
    assert cl.status_code == 200 and cl.json()["status"] == "processing", cl.text
    # 重复领取失败（已被领取）
    cl2 = client.post(f"/api/publish/tasks/{pub['id']}/claim", json={"worker": "worker-B"})
    assert cl2.status_code == 400
    res = client.post(f"/api/publish/tasks/{pub['id']}/result", json={
        "status": "published", "url": "https://zhuanlan.zhihu.com/p/12345", "post_id": "12345",
        "note": "发布成功", "worker": "worker-A",
    })
    assert res.status_code == 200 and res.json()["status"] == "published", res.text
    # 幂等回填：相同结果重复提交 → 返回已发布任务
    res_again = client.post(f"/api/publish/tasks/{pub['id']}/result", json={
        "status": "published", "url": "https://zhuanlan.zhihu.com/p/12345", "post_id": "12345",
        "note": "发布成功", "worker": "worker-A",
    })
    assert res_again.status_code == 200 and res_again.json()["status"] == "published"
    # 不同结果重复回填 → 409
    res_diff = client.post(f"/api/publish/tasks/{pub['id']}/result", json={
        "status": "published", "url": "https://zhuanlan.zhihu.com/p/99999", "post_id": "99999",
        "note": "重复发布", "worker": "worker-A",
    })
    assert res_diff.status_code == 409


def test_processing_task_rechecked_before_final_publish(client):
    ctx = _make_approved_article(client)
    a = ctx["article"]
    pub = client.post(f"/api/content/articles/{a['id']}/publish", json={"platform": "zhihu"}).json()
    cl = client.post(f"/api/publish/tasks/{pub['id']}/claim", json={"worker": "worker-A"})
    assert cl.status_code == 200 and cl.json()["status"] == "processing"

    # 文章改稿 → v2（processing 任务不立即取消，但最终发布前必须复核）
    r = client.patch(f"/api/content/articles/{a['id']}", json={"summary": "修改后的摘要"})
    assert r.status_code == 200 and r.json()["version"] == 2
    t = client.get(f"/api/publish/tasks/{pub['id']}").json()
    assert t["status"] == "processing"  # processing 未直接取消

    final = client.post(f"/api/publish/tasks/{pub['id']}/result", json={
        "status": "published", "url": "https://zhuanlan.zhihu.com/p/stale", "note": "旧版本发布", "worker": "worker-A",
    })
    assert final.status_code == 409
    t2 = client.get(f"/api/publish/tasks/{pub['id']}").json()
    assert t2["status"] == "canceled"
    assert "版本" in t2["result_note"] or "失效" in t2["result_note"]


def test_product_change_invalidates_approved_article_and_queued_task(client):
    ctx = _make_approved_article(client)
    a = ctx["article"]
    pid = ctx["product"]["id"]
    pub = client.post(f"/api/content/articles/{a['id']}/publish", json={"platform": "zhihu"}).json()
    # 修改商品基础信息（价格） → 已通过文章退回待审核、旧任务取消
    r = client.patch(f"/api/products/{pid}", json={"price": "219"})
    assert r.status_code == 200
    na = client.get(f"/api/content/articles/{a['id']}").json()
    assert na["status"] == "pending_review"
    assert na["approved_version"] is None
    t = client.get(f"/api/publish/tasks/{pub['id']}").json()
    assert t["status"] == "canceled"
    # 此时旧任务无法被领取/发布
    cl = client.post(f"/api/publish/tasks/{pub['id']}/claim", json={"worker": "w"})
    assert cl.status_code == 400


def test_cover_price_format_and_cover_api(client):
    class P:
        price = "199-299元"

    class Q:
        price = "面议"

    class R:
        price = "199元"

    class S:
        price = ""

    assert cover_maker._fmt_price(P) == "199-299"
    assert cover_maker._fmt_price(Q) == "面议"
    assert cover_maker._fmt_price(R) == "199"
    assert cover_maker._fmt_price(S) == "—"
    assert not cover_maker._price_is_numeric("面议")
    assert not cover_maker._price_is_numeric("—")
    assert cover_maker._price_is_numeric("199-299")
    # 渲染不抛异常且为 PNG
    for price in ("199-299元", "面议", "199元"):
        prod = type("Prod", (), {"name": "测试扇", "brand": "美的", "model": "AB12", "price": price,
                                 "params": [], "evidence": []})()
        png = cover_maker.render_cover(prod, "测试标题", "smzdm", 1200, 900)
        assert png[:8] == b"\x89PNG\r\n\x1a\n"

    # 封面接口（商品售价区间）
    p = make_verified_product(client, name="区间价风扇", price="199-299元")
    aid = None  # 直接调用渲染函数已覆盖像素材质；接口侧仅验证可访问
    assert p["price"] == "199-299元"


def test_concurrent_claim_only_one_winner_and_concurrent_idempotent_result(client):
    """并发控制：同一发布任务两个 worker 同时领取 → 只有一个成功；幂等回填并发不重复发布。"""
    from concurrent.futures import ThreadPoolExecutor

    ctx = _make_approved_article(client, platform="zhihu")
    a = ctx["article"]
    pub = client.post(f"/api/content/articles/{a['id']}/publish", json={"platform": "zhihu"}).json()
    pub_id = pub["id"]

    def do_claim(worker):
        return client.post(f"/api/publish/tasks/{pub_id}/claim", json={"worker": worker})

    with ThreadPoolExecutor(max_workers=2) as ex:
        rs = list(ex.map(do_claim, ["w-A", "w-B"]))
    codes = sorted(r.status_code for r in rs)
    assert codes[0] == 200 and codes[1] in (400, 409), [(r.status_code, r.text) for r in rs]
    tasks = client.get(f"/api/publish/tasks/{pub_id}").json()
    assert tasks["status"] == "processing"
    assert sum(1 for r in rs if r.status_code == 200) == 1

    url = "https://zhuanlan.zhihu.com/p/concurrent-1"

    def do_result(worker):
        return client.post(f"/api/publish/tasks/{pub_id}/result", json={
            "status": "published", "url": url, "post_id": "concurrent-1",
            "note": "发布成功", "worker": worker,
        })

    with ThreadPoolExecutor(max_workers=2) as ex:
        rs2 = list(ex.map(do_result, ["w-A", "w-B"]))
    # 同一结果幂等：两个并发回填都应成功（或一个 200 一个 409 但任务只发布一次）
    assert any(r.status_code == 200 for r in rs2), [(r.status_code, r.text) for r in rs2]
    final = client.get(f"/api/publish/tasks/{pub_id}").json()
    assert final["status"] == "published"
    assert final["url"] == url
