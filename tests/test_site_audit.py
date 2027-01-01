# -*- coding: utf-8 -*-
"""v0.7.3 站点 GEO 就绪度审计回归：robots AI 爬虫、llms.txt、sitemap、JSON-LD、可提取性。"""
from app.agent import site_audit


LONG_TEXT = "这是一段用于测试可提取性的商品参数说明正文，包含静音档位、功率、风量和适用场景，" * 12


def _good_html(noindex=False, jsonld=True):
    ld = ('<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product",'
          '"name":"测试风扇","brand":{"@type":"Brand","name":"美的"}}</script>') if jsonld else ""
    robots = '<meta name="robots" content="noindex">' if noindex else ""
    return ('<!doctype html><html><head><title>美的AB12 官方参数页</title>'
            '<meta name="description" content="美的AB12 电风扇官方参数与选购说明">'
            '<link rel="canonical" href="https://example.com/product/1">' + robots + ld +
            '</head><body><h1>美的AB12 电风扇</h1>'
            '<h2>核心参数</h2><table><tr><td>功率</td><td>15W</td></tr></table>'
            '<h2>常见问题 FAQ</h2><ul><li>一档噪声 26.6 dB</li><li>售价 199 元</li><li>适合卧室</li></ul>'
            '<p>' + LONG_TEXT + '</p></body></html>')


def _fake_pages(pages):
    def fake_fetch(url, timeout=8.0):
        if url not in pages:
            return 404, "", url, {}
        val = pages[url]
        if isinstance(val, Exception):
            raise val
        text, headers = val if isinstance(val, tuple) else (val, {})
        return 200, text, url, headers
    return fake_fetch


def test_site_audit_all_green_and_blocked_robots(client, monkeypatch):
    pages = {
        "https://example.com/product/1": _good_html(),
        "https://example.com/robots.txt": "User-agent: *\nDisallow: /admin\n",
        "https://example.com/llms.txt": "# 美的 AB12\n\n官方参数页与常见问题\n",
        "https://example.com/sitemap.xml": "<?xml version=\"1.0\"?><urlset><url><loc>https://example.com/product/1</loc></url></urlset>",
    }
    monkeypatch.setattr(site_audit, "_fetch", _fake_pages(pages))
    r = client.post("/api/geo/site-audit", json={"url": "https://example.com/product/1"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["error"] == "" and data["score"] == 100 and data["grade"] == "A", data
    by_id = {c["id"]: c for c in data["checks"]}
    for cid in ("https", "status", "robots_ai", "llms_txt", "sitemap", "jsonld", "meta", "indexable", "content_volume", "answer_structure"):
        assert by_id[cid]["status"] == "pass", (cid, by_id[cid])
    assert "Product" in by_id["jsonld"]["detail"]

    # robots 全站禁止 GPTBot → 该项失败并点名
    pages["https://example.com/robots.txt"] = "User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nDisallow: /admin\n"
    r2 = client.post("/api/geo/site-audit", json={"url": "https://example.com/product/1"})
    d2 = r2.json()
    rb = {c["id"]: c for c in d2["checks"]}["robots_ai"]
    assert rb["status"] == "fail" and "GPTBot" in rb["detail"]
    assert d2["score"] == 85

    # noindex + 无 JSON-LD → 对应失败
    pages["https://example.com/product/1"] = _good_html(noindex=True, jsonld=False)
    d3 = client.post("/api/geo/site-audit", json={"url": "https://example.com/product/1"}).json()
    by3 = {c["id"]: c for c in d3["checks"]}
    assert by3["indexable"]["status"] == "fail" and by3["jsonld"]["status"] == "warn"


def test_site_audit_rejects_private_urls_and_reports_fetch_error(client, monkeypatch):
    r = client.post("/api/geo/site-audit", json={"url": "http://localhost:16688"})
    assert r.status_code == 400 and "公网" in r.json()["detail"]
    r = client.post("/api/geo/site-audit", json={"url": "http://127.0.0.1/x"})
    assert r.status_code == 400
    r = client.post("/api/geo/site-audit", json={"url": "http://10.0.0.5/x"})
    assert r.status_code == 400
    r = client.post("/api/geo/site-audit", json={"url": ""})
    assert r.status_code == 400

    def boom(url, timeout=8.0):
        raise RuntimeError("连接超时")
    monkeypatch.setattr(site_audit, "_fetch", boom)
    r = client.post("/api/geo/site-audit", json={"url": "https://example.com"})
    assert r.status_code == 200
    data = r.json()
    assert data["score"] == 0 and "抓取失败" in data["error"]
