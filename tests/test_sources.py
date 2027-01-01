# -*- coding: utf-8 -*-
"""v0.8 信源库回归测试：CRUD / 从 AI 引用发现候选 / 官方页修复包。"""
import json

from app.agent import source_registry
from conftest import add_param, make_verified_product


def test_source_crud_and_summary(client):
    p = make_verified_product(client, name="信源测试风扇")
    pid = p["id"]
    r = client.post(f"/api/products/{pid}/sources", json={
        "source_type": "owned", "source_kind": "official_site", "name": "官网参数页",
        "url": "https://www.midea.cn/product/ab12", "platform": "website", "status": "planned",
    })
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["domain"] == "www.midea.cn" and s["source_type_label"] == "自有/官方"
    sid = s["id"]
    up = client.patch(f"/api/sources/{sid}", json={"status": "published", "notes": "已上线"})
    assert up.status_code == 200 and up.json()["status"] == "published"
    lst = client.get(f"/api/products/{pid}/sources").json()
    assert lst["total"] == 1 and lst["summary"]["by_type"]["owned"] == 1
    assert lst["sources"][0]["status"] == "published"
    # 过滤
    assert client.get(f"/api/products/{pid}/sources?source_type=owned").json()["sources"]
    assert client.get(f"/api/products/{pid}/sources?source_type=third_party").json()["sources"] == []
    # 非法字段
    assert client.post(f"/api/products/{pid}/sources", json={"source_type": "bad"}).status_code == 400
    assert client.post(f"/api/products/{pid}/sources", json={"source_kind": "bad"}).status_code == 400
    assert client.patch(f"/api/sources/{sid}", json={"status": "bad"}).status_code == 400
    assert client.delete(f"/api/sources/{sid}").status_code == 204
    assert client.get(f"/api/products/{pid}/sources").json()["total"] == 0


def test_discover_sources_from_ai_citations_and_dedupe(client):
    p = make_verified_product(client, name="引用发现风扇")
    pid = p["id"]
    for i in range(2):
        r = client.post("/api/ai-analysis/runs", json={
            "engine": "豆包", "question": "卧室安静风扇怎么选？", "answer": "可以考虑美的、米家等。",
            "citations": "知乎|问答|https://www.zhihu.com/question/123|参考\n新浪财经|测评|https://finance.sina.com.cn/article/1|参考",
            "product_id": pid, "phase": "baseline", "sample_index": i + 1,
        })
        assert r.status_code == 201, r.text
    r = client.post(f"/api/products/{pid}/sources/discover-from-citations")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["created"] == 2 and d["skipped"] == 0
    by_dom = {x["domain"]: x for x in d["sources"]}
    assert by_dom["www.zhihu.com"]["source_type"] == "ugc" and by_dom["www.zhihu.com"]["source_kind"] == "qa"
    assert by_dom["finance.sina.com.cn"]["source_type"] == "third_party"
    assert by_dom["finance.sina.com.cn"]["source_kind"] == "media"
    assert "2 次" in by_dom["www.zhihu.com"]["notes"]
    # 再跑不重复创建
    r2 = client.post(f"/api/products/{pid}/sources/discover-from-citations").json()
    assert r2["created"] == 0 and r2["skipped"] == 2
    # 列表里的 cited_count 来自 citations 匹配
    lst = client.get(f"/api/products/{pid}/sources").json()["sources"]
    zh = next(x for x in lst if x["domain"] == "www.zhihu.com")
    assert zh["cited_count"] == 2
    assert zh["index_status"] == "unmonitored"


def test_official_fixpack_uses_only_verified_facts(client):
    p = make_verified_product(client, name="修复包风扇")
    pid = p["id"]
    # 加一条未核验参数，修复包不能出现
    add_param(client, pid, "技术参数", "风量", "4321", "m³/min", evidence_quote="未核验4321", verify=False)
    r = client.post(f"/api/products/{pid}/sources/official-fixpack", json={"url": "https://www.midea.cn/product/ab12"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["placeholder_domain"] is False and d["origin"] == "https://www.midea.cn"
    assert "Allow: /" in d["robots_txt"] and "Sitemap: https://www.midea.cn/sitemap.xml" in d["robots_txt"]
    assert "# 修复包风扇" in d["llms_txt"] and "功率：15 W" in d["llms_txt"]
    assert "4321" not in d["llms_txt"] and "4321" not in d["page_md"]
    ld = json.loads(d["jsonld_text"])
    types = {x.get("@type") for x in ld["@graph"]}
    assert {"Product", "FAQPage", "Organization"} <= types
    prod = next(x for x in ld["@graph"] if x.get("@type") == "Product")
    assert prod["brand"]["name"] == "美的" and prod["offers"]["price"] == "199"
    assert prod["offers"]["priceCurrency"] == "CNY"
    assert d["faq"] and d["page_md"].startswith("# ") and "核心参数" in d["page_md"]
    assert len(d["checklist"]) >= 5
    # 无官方链接 → 占位域名提示
    d2 = client.post(f"/api/products/{pid}/sources/official-fixpack", json={}).json()
    assert d2["placeholder_domain"] is True and "your-domain.example" in d2["url"]


def test_classify_domain_helpers():
    assert source_registry.classify_domain("www.zhihu.com", "https://www.zhihu.com/question/1")[0] == "ugc"
    assert source_registry.classify_domain("baike.baidu.com", "https://baike.baidu.com/item/x")[1] == "encyclopedia"
    assert source_registry.classify_domain("www.jd.com", "https://www.jd.com/item/1")[1] == "ecommerce"
    assert source_registry.classify_domain("www.toutiao.com")[2] == "toutiao"
    assert source_registry.classify_domain("www.xinhuanet.com")[1] == "media"
