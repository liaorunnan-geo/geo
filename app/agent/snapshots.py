# -*- coding: utf-8 -*-
"""发布一致性快照（v0.7）：文章版本哈希 + 已核验商品事实快照 + 发布包哈希。"""
import hashlib
import json
from datetime import datetime, timezone

from . import factlib


def _canon(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def article_content_hash(article) -> str:
    """文章当前内容（标题/摘要/正文/标签）哈希；任何实质修改都会变化。"""
    tags = []
    try:
        tags = json.loads(getattr(article, "tags_json", "[]") or "[]")
    except Exception:
        tags = []
    payload = {
        "title": getattr(article, "title", "") or "",
        "summary": getattr(article, "summary", "") or "",
        "body": getattr(article, "body", "") or "",
        "tags": tags,
    }
    return _sha256(_canon(payload))


def product_snapshot(product) -> dict:
    """已核验商品事实快照（发布任务绑定用）；未核验/冲突参数不进入正式事实。"""
    facts = factlib.build_verified_facts(product)
    fact_list = [{
        "param_id": f["param_id"], "model": f["model"], "category": f["category"], "key": f["key"],
        "value": f["value"], "unit": f["unit"], "raw_unit": f["raw_unit"],
        "test_conditions": f["test_conditions"], "source": f["source"],
        "source_url": f["source_url"], "evidence_quote": f["evidence_quote"], "version": f["version"],
    } for f in facts]
    core = {
        "product_id": getattr(product, "id", None),
        "name": getattr(product, "name", "") or "",
        "brand": getattr(product, "brand", "") or "",
        "model": getattr(product, "model", "") or "",
        "category": getattr(product, "category", "") or "",
        "verified_facts": fact_list,
    }
    snap = dict(core)
    snap["snapshot_hash"] = _sha256(_canon(core))
    snap["fact_count"] = len(fact_list)
    snap["generated_at"] = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    return snap


def product_snapshot_hash(product) -> str:
    return product_snapshot(product)["snapshot_hash"]


def publication_package_hash(article, package: dict, product_hash: str) -> str:
    payload = {
        "article_version": getattr(article, "version", 1),
        "title": package.get("title_platform") or package.get("title") or "",
        "body": package.get("body") or "",
        "tags": package.get("tags") or [],
        "platform": package.get("platform") or "",
        "product_snapshot_hash": product_hash,
    }
    return _sha256(_canon(payload))
