# -*- coding: utf-8 -*-
"""九、数据库迁移回归测试：旧库加列/回填/幂等，保留现有业务数据。"""
import os
import tempfile

from sqlalchemy import create_engine, inspect, text

from app.migrate import run_migrations

OLD_SCHEMA = [
    """CREATE TABLE products (
        id INTEGER PRIMARY KEY, name VARCHAR(256), brand VARCHAR(128), model VARCHAR(128),
        category VARCHAR(64), price VARCHAR(64), release_date VARCHAR(64), status VARCHAR(32),
        created_at DATETIME, updated_at DATETIME)""",
    """CREATE TABLE product_params (
        id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, category VARCHAR(64) NOT NULL,
        key VARCHAR(128) NOT NULL, value TEXT, unit VARCHAR(32), source TEXT, source_url VARCHAR(1024),
        test_conditions TEXT, verified BOOLEAN, created_at DATETIME, updated_at DATETIME)""",
    """CREATE TABLE content_articles (
        id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, persona VARCHAR(64), persona_label VARCHAR(128),
        platform VARCHAR(64), platform_label VARCHAR(64), title VARCHAR(300), body TEXT,
        tags_json TEXT, summary TEXT, meta_json TEXT, word_count INTEGER, source VARCHAR(16),
        status VARCHAR(32), created_at DATETIME, updated_at DATETIME)""",
    """CREATE TABLE content_publications (
        id INTEGER PRIMARY KEY, article_id INTEGER NOT NULL, platform VARCHAR(64) NOT NULL,
        platform_label VARCHAR(64), account VARCHAR(128), status VARCHAR(32), skill_id VARCHAR(64),
        skill_name VARCHAR(128), preflight_json TEXT, plan_json TEXT, meta_json TEXT,
        url VARCHAR(1024), post_id VARCHAR(128), result_note TEXT, evidence_json TEXT,
        worker VARCHAR(128), claimed_at DATETIME, finished_at DATETIME,
        created_at DATETIME, updated_at DATETIME)""",
    """CREATE TABLE ai_analysis_runs (
        id INTEGER PRIMARY KEY, product_id INTEGER, question_text TEXT NOT NULL, engine VARCHAR(32) NOT NULL,
        search_enabled BOOLEAN, answer_text TEXT, recommendations_json TEXT, why_json TEXT,
        citations_json TEXT, evidence_json TEXT, brands_json TEXT, our_mentioned BOOLEAN,
        our_comment TEXT, missing_info_json TEXT, analysis_json TEXT, source VARCHAR(16), created_at DATETIME)""",
]


def _old_db():
    fd, path = tempfile.mkstemp(suffix=".db", prefix="geo_mig_")
    os.close(fd)
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as c:
        for sql in OLD_SCHEMA:
            c.execute(text(sql))
        c.execute(text("INSERT INTO products VALUES (1,'老商品','美的','OLD1','电风扇','199','','verified','2026-01-01','2026-01-01')"))
        c.execute(text("INSERT INTO product_params VALUES (10,1,'技术参数','功率','50','W','官网','','',1,'2026-01-01','2026-01-01')"))
        c.execute(text("INSERT INTO product_params VALUES (11,1,'技术参数','噪声','26','dB','官网','','1档',0,'2026-01-01','2026-01-01')"))
        c.execute(text("INSERT INTO content_articles VALUES (20,1,'student','学生党','zhihu','知乎','旧文章','正文','[]','摘要','{}',2,'rule','approved','2026-01-01','2026-01-01')"))
        c.execute(text("INSERT INTO content_publications VALUES (30,20,'zhihu','知乎','','published','publish_browser_zhihu','知乎发布','{}','[]','{}','https://zhuanlan.zhihu.com/p/1','1','ok','[]','w','2026-01-01','2026-01-01','2026-01-01','2026-01-01')"))
        c.execute(text("INSERT INTO ai_analysis_runs VALUES (40,1,'问题','豆包',1,'回答','[]','[]','[]','[]','[]',1,'提及','[]','{}','browser','2026-01-01')"))
    return engine, path


def test_migration_adds_columns_backfills_and_preserves_data():
    engine, path = _old_db()
    try:
        rep = run_migrations(engine)
        assert "product_params" not in rep["tables_created"]
        assert any("product_params.verify_status" in x for x in rep["added_columns"])
        assert any("content_articles.version" in x for x in rep["added_columns"])
        assert any("content_publications.idempotency_key" in x for x in rep["added_columns"])
        assert any("ai_analysis_runs.metrics_json" in x for x in rep["added_columns"])
        assert any("ai_analysis_runs.sample_index" in x for x in rep["added_columns"])
        assert rep["tables_created"] and "product_param_versions" in rep["tables_created"]
        assert "data_gap_tasks" in rep["tables_created"]
        assert "index_monitor_records" in rep["tables_created"]

        insp = inspect(engine)
        pp = {c["name"] for c in insp.get_columns("product_params")}
        assert {"raw_unit", "evidence_quote", "extract_method", "verify_status", "conflict_flag",
                "conflict_detail", "version"} <= pp
        ca = {c["name"] for c in insp.get_columns("content_articles")}
        assert {"version", "approved_version", "fact_check_json", "compliance_json"} <= ca
        cp = {c["name"] for c in insp.get_columns("content_publications")}
        assert {"article_version", "article_hash", "product_snapshot_json",
                "product_snapshot_hash", "idempotency_key"} <= cp
        ar = {c["name"] for c in insp.get_columns("ai_analysis_runs")}
        assert {"question_id", "phase", "test_batch", "brand_mentioned", "model_mentioned",
                "positive_recommendation", "negative_mentioned", "first_recommendation",
                "official_cited", "content_cited", "param_accuracy", "metrics_json", "sample_index"} <= ar
        assert any(idx["name"] == "uq_content_publications_idempotency_key"
                   for idx in insp.get_indexes("content_publications"))

        with engine.connect() as c:
            # 旧数据仍在
            assert c.execute(text("SELECT COUNT(*) FROM products")).scalar() == 1
            # 回填：verified=1 → verify_status=verified；raw_unit/version/extract_method
            r10 = dict(c.execute(text("SELECT * FROM product_params WHERE id=10")).mappings().first())
            assert r10["verified"] == 1 and r10["verify_status"] == "verified"
            assert r10["raw_unit"] == "W" and r10["version"] == 1 and r10["extract_method"] == "manual"
            r11 = c.execute(text("SELECT * FROM product_params WHERE id=11")).mappings().first()
            assert r11["verify_status"] == "pending"
            # 文章回填
            a = c.execute(text("SELECT * FROM content_articles WHERE id=20")).mappings().first()
            assert a["version"] == 1 and a["approved_version"] == 1
            assert a["fact_check_json"] == "{}"
            # 发布任务回填
            p = c.execute(text("SELECT * FROM content_publications WHERE id=30")).mappings().first()
            assert p["article_version"] == 1 and p["product_snapshot_hash"] == ""
            assert p["idempotency_key"] is None and p["url"] == "https://zhuanlan.zhihu.com/p/1"
            # AI 分析回填
            r = c.execute(text("SELECT * FROM ai_analysis_runs WHERE id=40")).mappings().first()
            assert r["phase"] == "baseline" and r["metrics_json"] == "{}"
            assert r["sample_index"] == 1
            assert r["answer_text"] == "回答"

        # 再次迁移幂等：不重复加列、不破坏数据
        rep2 = run_migrations(engine)
        assert rep2["added_columns"] == []
        with engine.connect() as c:
            assert c.execute(text("SELECT COUNT(*) FROM products")).scalar() == 1
            assert c.execute(text("SELECT verify_status FROM product_params WHERE id=10")).scalar() == "verified"
            # 新表可用
            assert c.execute(text("SELECT COUNT(*) FROM product_param_versions")).scalar() == 0
            assert c.execute(text("SELECT COUNT(*) FROM data_gap_tasks")).scalar() == 0
            # 唯一索引允许多个 NULL、拒绝重复非 NULL
            c.execute(text("UPDATE content_publications SET idempotency_key='k1' WHERE id=30"))
            c.commit()
            try:
                c.execute(text(
                    "INSERT INTO content_publications (article_id, platform, idempotency_key) VALUES (20,'zhihu','k1')"))
                c.commit()
                raise AssertionError("重复 idempotency_key 应被唯一索引拒绝")
            except Exception as e:
                c.rollback()
                assert "unique" in str(e).lower() or "unique" in type(e).__name__.lower() or "integrity" in str(e).lower()
    finally:
        engine.dispose()
        if os.path.exists(path):
            os.remove(path)
