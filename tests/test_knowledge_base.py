# -*- coding: utf-8 -*-
"""二、商品知识库模块回归测试：版本 / 核验重置 / 基础信息同步 / 证据追溯 / 冲突检测 / 仅用已核验事实生成。"""
from app.agent import content_writer
from conftest import add_param, create_product


def _find(params, key, cond=None):
    for p in params:
        if p["key"] == key and (cond is None or (p.get("test_conditions") or "") == cond):
            return p
    return None


def test_param_version_history(client):
    p = create_product(client)
    pid = p["id"]
    prm = add_param(client, pid, "技术参数", "功率", "15", "W")
    assert prm["version"] == 1
    r = client.patch(f"/api/params/{prm['id']}", json={"value": "18"})
    assert r.status_code == 200
    assert r.json()["version"] == 2
    vers = client.get(f"/api/params/{prm['id']}/versions").json()
    assert len(vers) >= 2
    assert vers[0]["version"] == 2 and vers[0]["value"] == "18"
    assert any(v["change_type"] == "create" for v in vers)
    assert any(v["change_type"] == "update" for v in vers)
    # 删除后历史仍保留
    assert client.delete(f"/api/params/{prm['id']}").status_code == 204
    vers2 = client.get(f"/api/params/{prm['id']}/versions").json()
    assert any(v["change_type"] == "delete" for v in vers2)


def test_edit_param_resets_verification(client):
    p = create_product(client)
    pid = p["id"]
    prm = add_param(client, pid, "技术参数", "功率", "15", "W", verify=True)
    assert prm["verified"] is True and prm["verify_status"] == "verified"
    r = client.patch(f"/api/params/{prm['id']}", json={"value": "18"}).json()
    assert r["verified"] is False
    assert r["verify_status"] == "pending"
    assert r["version"] == 2
    # 仅切换核验不重置值
    r2 = client.patch(f"/api/params/{prm['id']}", json={"verified": True}).json()
    assert r2["verified"] is True and r2["value"] == "18"
    # 改测试条件也重置
    r3 = client.patch(f"/api/params/{prm['id']}", json={"test_conditions": "2档"}).json()
    assert r3["verified"] is False and r3["verify_status"] == "pending"


def test_basic_info_sync_modify_and_clear(client):
    p = create_product(client, name="同步测试扇", brand="美的", model="AB12", price="199")
    pid = p["id"]
    params = p["params"]
    assert _find(params, "售价")["value"] == "199"
    sale_id = _find(params, "售价")["id"]

    # 改基础信息 → 参数同步（并重置核验/版本）
    r = client.patch(f"/api/products/{pid}", json={"price": "299", "brand": "格力"}).json()
    assert r["price"] == "299" and r["brand"] == "格力"
    sale = _find(r["params"], "售价")
    assert sale["id"] == sale_id and sale["value"] == "299"
    assert sale["verified"] is False and sale["verify_status"] == "pending"
    assert sale["version"] >= 2
    assert _find(r["params"], "品牌")["value"] == "格力"

    # 清空基础信息 → 对应参数删除，但历史版本保留
    r2 = client.patch(f"/api/products/{pid}", json={"price": "", "brand": ""}).json()
    assert r2["price"] == "" and r2["brand"] == ""
    assert _find(r2["params"], "售价") is None
    assert _find(r2["params"], "品牌") is None
    vers = client.get(f"/api/params/{sale_id}/versions").json()
    assert any(v["change_type"] == "delete" for v in vers)

    # 参数反向同步商品字段
    model_prm = _find(r2["params"], "型号")
    r3 = client.patch(f"/api/params/{model_prm['id']}", json={"value": "NEW-MODEL"}).json()
    assert r3["value"] == "NEW-MODEL"
    prod = client.get(f"/api/products/{pid}").json()
    assert prod["model"] == "NEW-MODEL"

    # 删除基础信息参数 → 清空对应商品字段
    brand_prm = add_param(client, pid, "基础信息", "品牌", "海尔")
    client.patch(f"/api/params/{brand_prm['id']}", json={"verified": True})
    assert client.delete(f"/api/params/{brand_prm['id']}").status_code == 204
    prod2 = client.get(f"/api/products/{pid}").json()
    assert prod2["brand"] == ""


def test_param_must_trace_to_evidence(client):
    p = create_product(client)
    pid = p["id"]
    # 三项来源证据全空 → 400
    r = client.post(f"/api/products/{pid}/params", json={
        "category": "技术参数", "key": "功率", "value": "15", "unit": "W",
        "source": "", "source_url": "", "evidence_quote": "",
    })
    assert r.status_code == 400
    assert "证据" in r.json()["detail"]
    # 仅 evidence_quote 可追溯 → 通过
    r2 = client.post(f"/api/products/{pid}/params", json={
        "category": "技术参数", "key": "功率", "value": "15", "unit": "W",
        "evidence_quote": "官网参数页原文：额定功率15W",
    })
    assert r2.status_code == 201, r2.text
    prm = r2.json()
    assert prm["evidence_quote"] == "官网参数页原文：额定功率15W"
    # 修改时清空所有证据 → 400
    r3 = client.patch(f"/api/params/{prm['id']}", json={
        "source": "", "source_url": "", "evidence_quote": "",
    })
    assert r3.status_code == 400


def test_conflict_detection_same_condition_only(client):
    p = create_product(client)
    pid = p["id"]
    a = add_param(client, pid, "技术参数", "噪声", "26", "dB", test_conditions="1档", verify=True)
    b = add_param(client, pid, "技术参数", "噪声", "28", "dB", test_conditions="1档")
    assert b["conflict_flag"] is True and b["verify_status"] == "conflict"
    detail = client.get(f"/api/products/{pid}").json()
    noises_1 = [x for x in detail["params"] if x["key"] == "噪声" and x["test_conditions"] == "1档"]
    assert len(noises_1) == 2
    assert all(x["conflict_flag"] and x["verify_status"] == "conflict" and not x["verified"] for x in noises_1)
    assert all(x["conflict_detail"] for x in noises_1)

    # 不同测试条件不是冲突（多条件并存）
    c = add_param(client, pid, "技术参数", "噪声", "55", "dB", test_conditions="高档")
    assert c["conflict_flag"] is False and c["verify_status"] == "pending"

    conf = client.get(f"/api/products/{pid}/conflicts").json()
    assert conf["total"] >= 1
    grp = conf["conflicts"][0]
    assert grp["key"] == "噪声" and grp["test_conditions"] == "1档"
    assert {x["value"] for x in grp["candidates"]} == {"26", "28"}


def test_formal_content_only_uses_verified_facts(client):
    p = create_product(client, name="核验测试扇", brand="美的", model="AB12", price="199")
    pid = p["id"]
    # 未核验参数：不能被内容生成使用
    add_param(client, pid, "技术参数", "噪声", "26", "dB", test_conditions="1档")
    add_param(client, pid, "技术参数", "风量", "99", "m³/min")
    client.post(f"/api/products/{pid}/questions", json={
        "intent": "静音", "question": "卧室晚上安静的风扇怎么选？", "is_key": True, "priority": 90,
    })
    r = client.post(f"/api/products/{pid}/content/generate", json={"persona": "student", "platform": "zhihu"})
    assert r.status_code == 400
    assert "已核验" in r.json()["detail"]

    # 核验噪声（风量保持未核验）
    detail = client.get(f"/api/products/{pid}").json()
    noise = [x for x in detail["params"] if x["key"] == "噪声"][0]
    client.patch(f"/api/params/{noise['id']}", json={"verified": True})

    ctx = content_writer.build_product_context(_obj(detail), verified_only=True)
    assert "99" not in ctx  # 未核验风量不进入上下文

    r2 = client.post(f"/api/products/{pid}/content/generate", json={"persona": "student", "platform": "zhihu"})
    assert r2.status_code == 201, r2.text
    job = client.get(f"/api/jobs/{r2.json()['job_id']}").json()
    assert job["status"] == "success", job["log"]
    arts = client.get(f"/api/content/articles?product_id={pid}").json()
    assert len(arts) == 1
    art = arts[0]
    assert art["status"] == "pending_review"
    assert "99" not in art["body"]
    assert "26" in art["body"]
    # 事实核验通过，且声明绑定到已核验参数 id
    assert art["fact_check"]["passed"] is True, art["fact_check"].get("errors")
    for vc in art["fact_check"]["verified_claims"]:
        assert vc["param_id"] == noise["id"]
        assert vc["evidence_quote"]


class _Obj:
    """把 API dict 包成对象供 build_product_context 使用。"""
    def __init__(self, d):
        self.__dict__.update(d)
        self.params = [_Obj(x) for x in d.get("params", [])]
        self.evidence = []


def _obj(d):
    return _Obj(d)
