# -*- coding: utf-8 -*-
"""数据库迁移（v0.7）：幂等加列 / 建表 / 回填，兼容 PostgreSQL 与 SQLite，保留现有业务数据。

用法：
  - 应用启动时自动调用 run_migrations(engine)
  - 手动执行：python -m app.migrate
"""
import sys

from sqlalchemy import inspect, text

from .db import Base, engine as default_engine

# 旧表需要新增的列（table -> [(column, DDL 类型与默认值)]）
COLUMN_MIGRATIONS = {
    "product_params": [
        ("raw_unit", "VARCHAR(32) DEFAULT ''"),
        ("evidence_quote", "TEXT DEFAULT ''"),
        ("extract_method", "VARCHAR(32) DEFAULT 'manual'"),
        ("verify_status", "VARCHAR(32) DEFAULT 'pending'"),
        ("conflict_flag", "BOOLEAN DEFAULT FALSE"),
        ("conflict_detail", "TEXT DEFAULT ''"),
        ("version", "INTEGER DEFAULT 1"),
    ],
    "content_articles": [
        ("version", "INTEGER DEFAULT 1"),
        ("approved_version", "INTEGER"),
        ("fact_check_json", "TEXT DEFAULT '{}'"),
        ("compliance_json", "TEXT DEFAULT '{}'"),
    ],
    "content_publications": [
        ("article_version", "INTEGER DEFAULT 1"),
        ("article_hash", "VARCHAR(64) DEFAULT ''"),
        ("product_snapshot_json", "TEXT DEFAULT '{}'"),
        ("product_snapshot_hash", "VARCHAR(64) DEFAULT ''"),
        ("idempotency_key", "VARCHAR(160)"),
    ],
    "ai_analysis_runs": [
        ("question_id", "INTEGER"),
        ("phase", "VARCHAR(16) DEFAULT 'baseline'"),
        ("test_batch", "VARCHAR(64) DEFAULT ''"),
        ("brand_mentioned", "BOOLEAN DEFAULT FALSE"),
        ("model_mentioned", "BOOLEAN DEFAULT FALSE"),
        ("positive_recommendation", "BOOLEAN DEFAULT FALSE"),
        ("negative_mentioned", "BOOLEAN DEFAULT FALSE"),
        ("first_recommendation", "BOOLEAN DEFAULT FALSE"),
        ("official_cited", "BOOLEAN DEFAULT FALSE"),
        ("content_cited", "BOOLEAN DEFAULT FALSE"),
        ("param_accuracy", "FLOAT"),
        ("metrics_json", "TEXT DEFAULT '{}'"),
        ("sample_index", "INTEGER DEFAULT 1"),
    ],
}


def _existing_columns(conn, table: str) -> set:
    insp = inspect(conn)
    if table not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def _existing_indexes(conn, table: str) -> set:
    insp = inspect(conn)
    if table not in insp.get_table_names():
        return set()
    names = set()
    for idx in insp.get_indexes(table) or []:
        if idx.get("name"):
            names.add(idx["name"])
    return names


def run_migrations(engine=None, verbose: bool = False) -> dict:
    """幂等执行迁移；返回 {added_columns, tables_created, backfilled}。"""
    from . import models  # noqa: F401  确保模型已注册到 Base.metadata

    engine = engine or default_engine
    report = {"added_columns": [], "backfilled": [], "indexes_created": []}

    # 1) 新表（create_all 只建缺失表，不改旧表结构）
    before_tables = set(inspect(engine).get_table_names())
    Base.metadata.create_all(bind=engine)
    after_tables = set(inspect(engine).get_table_names())
    report["tables_created"] = sorted(after_tables - before_tables)

    # 2) 旧表加列
    with engine.begin() as conn:
        for table, cols in COLUMN_MIGRATIONS.items():
            existing = _existing_columns(conn, table)
            if not existing:
                continue
            for col, ddl in cols:
                if col in existing:
                    continue
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))
                report["added_columns"].append(f"{table}.{col}")

        # 3) 唯一索引（idempotency_key，NULL 不冲突）
        idx_name = "uq_content_publications_idempotency_key"
        if "content_publications" in after_tables and idx_name not in _existing_indexes(conn, "content_publications"):
            conn.execute(text(
                f"CREATE UNIQUE INDEX {idx_name} ON content_publications (idempotency_key)"
            ))
            report["indexes_created"].append(idx_name)

        # 4) 回填历史数据（可重复执行）
        if "product_params" in after_tables:
            backfills = [
                # 旧 verified=True → verify_status='verified'
                "UPDATE product_params SET verify_status = 'verified' "
                "WHERE verified = TRUE AND (verify_status IS NULL OR verify_status IN ('', 'pending'))",
                "UPDATE product_params SET verify_status = 'pending' WHERE verify_status IS NULL OR verify_status = ''",
                "UPDATE product_params SET raw_unit = unit WHERE raw_unit IS NULL OR raw_unit = ''",
                "UPDATE product_params SET extract_method = 'manual' WHERE extract_method IS NULL OR extract_method = ''",
                "UPDATE product_params SET conflict_detail = '' WHERE conflict_detail IS NULL",
                "UPDATE product_params SET version = 1 WHERE version IS NULL OR version < 1",
            ]
            for sql in backfills:
                r = conn.execute(text(sql))
                report["backfilled"].append({"sql": sql[:60], "rows": r.rowcount})

        if "content_articles" in after_tables:
            for sql in [
                "UPDATE content_articles SET version = 1 WHERE version IS NULL OR version < 1",
                "UPDATE content_articles SET approved_version = version "
                "WHERE status = 'approved' AND approved_version IS NULL",
                "UPDATE content_articles SET fact_check_json = '{}' WHERE fact_check_json IS NULL OR fact_check_json = ''",
                "UPDATE content_articles SET compliance_json = '{}' WHERE compliance_json IS NULL OR compliance_json = ''",
            ]:
                r = conn.execute(text(sql))
                report["backfilled"].append({"sql": sql[:60], "rows": r.rowcount})

        if "content_publications" in after_tables:
            for sql in [
                "UPDATE content_publications SET article_version = 1 WHERE article_version IS NULL OR article_version < 1",
                "UPDATE content_publications SET article_hash = '' WHERE article_hash IS NULL",
                "UPDATE content_publications SET product_snapshot_json = '{}' WHERE product_snapshot_json IS NULL OR product_snapshot_json = ''",
                "UPDATE content_publications SET product_snapshot_hash = '' WHERE product_snapshot_hash IS NULL",
            ]:
                r = conn.execute(text(sql))
                report["backfilled"].append({"sql": sql[:60], "rows": r.rowcount})

        if "ai_analysis_runs" in after_tables:
            for sql in [
                "UPDATE ai_analysis_runs SET phase = 'baseline' WHERE phase IS NULL OR phase = ''",
                "UPDATE ai_analysis_runs SET test_batch = '' WHERE test_batch IS NULL",
                "UPDATE ai_analysis_runs SET metrics_json = '{}' WHERE metrics_json IS NULL OR metrics_json = ''",
                "UPDATE ai_analysis_runs SET sample_index = 1 WHERE sample_index IS NULL OR sample_index < 1",
            ]:
                r = conn.execute(text(sql))
                report["backfilled"].append({"sql": sql[:60], "rows": r.rowcount})

    if verbose:
        print("tables_created:", report["tables_created"])
        print("added_columns:", report["added_columns"])
        print("indexes_created:", report["indexes_created"])
        print("backfilled:", len(report["backfilled"]))
    return report


if __name__ == "__main__":
    run_migrations(default_engine, verbose=True)
    print("migration done")
    sys.exit(0)
