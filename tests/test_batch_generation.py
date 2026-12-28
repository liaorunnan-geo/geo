# -*- coding: utf-8 -*-
"""批量内容生成（v0.7.2：一次产出多篇）回归测试。"""
from app.agent import orchestrator
from conftest import make_verified_product


def _add_questions(client, pid, n=4):
    intents = ["静音", "价格", "节能", "功能", "选购", "场景"]
    ids = []
    for i in range(n):
        r = client.post(f"/api/products/{pid}/questions", json={
            "intent": intents[i % len(intents)],
            "question": f"批量测试问题 {i + 1}：这款风扇怎么选？",
            "is_key": True, "priority": 90 - i,
        })
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    return ids


def test_batch_generate_matrix_creates_articles_with_split_questions(client):
    """2 人群 × 2 平台 + 4 个问题轮流分配 → 一次生成 4 篇，全部待审核且事实核验通过。"""
    p = make_verified_product(client, name="批量测试风扇1")
    pid = p["id"]
    qids = _add_questions(client, pid, 4)
    r = client.post(f"/api/products/{pid}/content/generate-batch", json={
        "personas": ["student", "value_buyer"],
        "platforms": ["zhihu", "smzdm"],
        "question_ids": qids,
        "split_questions": True,
    })
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["total"] == 4 and data["split_questions"] is True
    assert data["batch_id"].startswith("b")
    assert len(data["jobs"]) == 4
    combos = {(j["persona"], j["platform"]) for j in data["jobs"]}
    assert combos == {("student", "zhihu"), ("student", "smzdm"), ("value_buyer", "zhihu"), ("value_buyer", "smzdm")}
    # 4 个问题按组合轮流分配：每个组合恰好 1 个、4 组合并覆盖全部问题
    assigned = [j["question_ids"] for j in data["jobs"]]
    assert all(len(x) == 1 for x in assigned)
    assert sorted(x[0] for x in assigned) == sorted(qids)

    for j in data["jobs"]:
        job = client.get(f"/api/jobs/{j['job_id']}").json()
        assert job["status"] == "success", job["log"]
        assert data["batch_id"] in (job.get("input_summary") or "")

    arts = client.get(f"/api/content/articles?product_id={pid}").json()
    assert len(arts) == 4
    for a in arts:
        assert a["status"] == "pending_review" and a["version"] == 1
        assert a["fact_check"]["passed"] is True, a["fact_check"].get("errors")
        assert a["fact_check"]["verified_claims"]
        assert (a.get("meta") or {}).get("prompt_version")


def test_batch_generate_unsplit_shares_all_questions(client):
    """split_questions=False：每篇都回应同一组问题。"""
    p = make_verified_product(client, name="批量测试风扇2")
    pid = p["id"]
    qids = _add_questions(client, pid, 2)
    r = client.post(f"/api/products/{pid}/content/generate-batch", json={
        "combos": [{"persona": "senior", "platform": "toutiao"}, {"persona": "student", "platform": "zhihu"}],
        "question_ids": qids, "split_questions": False,
    })
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["total"] == 2 and data["split_questions"] is False
    assert all(j["question_ids"] == qids for j in data["jobs"])
    arts = client.get(f"/api/content/articles?product_id={pid}").json()
    assert len(arts) == 2


def test_batch_generate_dedupes_and_rejects_bad_input(client, monkeypatch):
    """重复组合自动去重；停用平台 400；超过上限 400；空人群/平台 400。"""
    p = make_verified_product(client, name="批量测试风扇3")
    pid = p["id"]

    # 重复组合去重 → 只生成 1 篇（用 no-op 替代真实生成，只校验排队参数）
    calls = []
    monkeypatch.setattr(orchestrator, "run_content_job", lambda jid: calls.append(jid))
    r = client.post(f"/api/products/{pid}/content/generate-batch", json={
        "combos": [{"persona": "student", "platform": "zhihu"}, {"persona": "student", "platform": "zhihu"}],
    })
    assert r.status_code == 201, r.text
    assert r.json()["total"] == 1 and len(calls) == 1

    # 小红书停用 → 400
    r = client.post(f"/api/products/{pid}/content/generate-batch", json={
        "personas": ["student"], "platforms": ["xiaohongshu"],
    })
    assert r.status_code == 400 and "停用" in r.json()["detail"]

    # 6 人群 × 3 平台 = 18 篇 > 12 上限 → 400
    r = client.post(f"/api/products/{pid}/content/generate-batch", json={
        "personas": ["student", "young_pro", "mom_family", "senior", "value_buyer", "general"],
        "platforms": ["zhihu", "smzdm", "toutiao"],
    })
    assert r.status_code == 400 and "上限" in r.json()["detail"]

    # 空人群 / 空平台 → 400
    assert client.post(f"/api/products/{pid}/content/generate-batch", json={"personas": [], "platforms": ["zhihu"]}).status_code == 400
    assert client.post(f"/api/products/{pid}/content/generate-batch", json={"personas": ["student"], "platforms": []}).status_code == 400


def test_batch_generate_defaults_exclude_disabled_platforms(client, monkeypatch):
    """不传人群/平台：默认 3 人群 × 全部可用发布平台（排除已停用渠道），且平台均为可发布平台。"""
    p = make_verified_product(client, name="批量测试风扇4")
    pid = p["id"]
    calls = []
    monkeypatch.setattr(orchestrator, "run_content_job", lambda jid: calls.append(jid))
    r = client.post(f"/api/products/{pid}/content/generate-batch", json={})
    assert r.status_code == 201, r.text
    data = r.json()
    plats = {j["platform"] for j in data["jobs"]}
    assert "xiaohongshu" not in plats and plats == {"zhihu", "smzdm", "toutiao"}
    assert data["total"] == 9 and len(calls) == 9
    assert {j["persona"] for j in data["jobs"]} == {"value_buyer", "student", "senior"}


def test_batch_generate_requires_verified_params(client):
    """没有已核验非基础参数：批量生成同样被拒绝（正式内容只用已核验事实）。"""
    r = client.post("/api/products", json={"name": "未核验风扇", "brand": "测试", "model": "X1", "category": "电风扇", "price": "99"})
    pid = r.json()["id"]
    r2 = client.post(f"/api/products/{pid}/content/generate-batch", json={"personas": ["student"], "platforms": ["zhihu"]})
    assert r2.status_code == 400 and ("核验" in r2.json()["detail"] or "基础信息" in r2.json()["detail"])


def test_recheck_endpoint_refreshes_fact_check_without_version_bump(client):
    """recheck：只重跑事实核验/合规审核并刷新结果，不改版本号与审核状态。"""
    p = make_verified_product(client, name="批量测试风扇5")
    pid = p["id"]
    _add_questions(client, pid, 1)
    r = client.post(f"/api/products/{pid}/content/generate-batch", json={
        "combos": [{"persona": "student", "platform": "zhihu"}], "question_ids": [], "split_questions": False,
    })
    assert r.status_code == 201, r.text
    art = client.get(f"/api/content/articles?product_id={pid}").json()[0]
    rr = client.post(f"/api/content/articles/{art['id']}/recheck")
    assert rr.status_code == 200, rr.text
    d = rr.json()
    assert d["version"] == 1 and d["status"] == "pending_review"
    assert d["fact_check"]["passed"] is True
