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
    "user_questions": [
        ("intent_dimension", "VARCHAR(24) DEFAULT ''"),
        ("intent_elements_json", "TEXT DEFAULT '{}'"),
        ("content_form", "VARCHAR(64) DEFAULT ''"),
        ("channel_suggestion", "VARCHAR(255) DEFAULT ''"),
        ("funnel_stage", "VARCHAR(24) DEFAULT ''"),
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

        if "user_questions" in after_tables:
            # v0.8：旧问题按规则回填五维意图（task/scene/comparison/emotion/result），后续可人工改
            dim_case = (
                "CASE "
                "WHEN question LIKE '%着急%' OR question LIKE '%担心%' OR question LIKE '%怕%' OR question LIKE '%睡不着%' "
                "OR question LIKE '%崩溃%' OR question LIKE '%求助%' OR question LIKE '%后悔%' OR question LIKE '%难受%' "
                "OR question LIKE '%怎么办%' THEN 'emotion' "
                "WHEN question LIKE '%排行%' OR question LIKE '%排名%' OR question LIKE '%最好%' OR question LIKE '%哪个牌子%' "
                "OR question LIKE '%靠谱吗%' OR question LIKE '%有用吗%' OR question LIKE '%测评%' OR question LIKE '%新品%' "
                "OR question LIKE '%成功案例%' THEN 'result' "
                "WHEN question LIKE '%对比%' OR question LIKE '%还是%' OR question LIKE '%哪个好%' OR question LIKE '%怎么选%' "
                "OR question LIKE '%区别%' OR question LIKE '%值不值%' OR question LIKE '%值得买吗%' "
                "OR intent IN ('对比','选购') THEN 'comparison' "
                "WHEN question LIKE '%宿舍%' OR question LIKE '%卧室%' OR question LIKE '%客厅%' OR question LIKE '%办公室%' "
                "OR question LIKE '%租房%' OR question LIKE '%婴儿%' OR question LIKE '%宝宝%' OR question LIKE '%宠物%' "
                "OR intent = '场景' THEN 'scene' "
                "ELSE 'task' END"
            )
            sqls = [
                f"UPDATE user_questions SET intent_dimension = {dim_case} WHERE intent_dimension IS NULL OR intent_dimension = ''",
                "UPDATE user_questions SET intent_elements_json = '{}' WHERE intent_elements_json IS NULL OR intent_elements_json = ''",
                "UPDATE user_questions SET content_form = CASE intent_dimension "
                "WHEN 'task' THEN '保姆级实操手册/分步教程' WHEN 'scene' THEN '场景化叙事/故事/指南' "
                "WHEN 'comparison' THEN '对比文/评测' WHEN 'emotion' THEN '情绪安抚+应急预案' "
                "WHEN 'result' THEN '成功案例/逆袭故事/新品发布/排行榜' ELSE content_form END "
                "WHERE content_form IS NULL OR content_form = ''",
                "UPDATE user_questions SET channel_suggestion = CASE intent_dimension "
                "WHEN 'task' THEN '官网、百度百家、百度经验、知乎、小红书' WHEN 'scene' THEN '小红书、公众号、携程、马蜂窝等' "
                "WHEN 'comparison' THEN '什么值得买、B站、行业垂直媒体' WHEN 'emotion' THEN '公众号、小红书、豆瓣小组、微博、百度贴吧' "
                "WHEN 'result' THEN '新闻媒体、雪球、领英、知识星球' ELSE channel_suggestion END "
                "WHERE channel_suggestion IS NULL OR channel_suggestion = ''",
                "UPDATE user_questions SET funnel_stage = CASE intent_dimension "
                "WHEN 'task' THEN 'awareness' WHEN 'scene' THEN 'awareness' WHEN 'comparison' THEN 'decision' "
                "WHEN 'emotion' THEN 'decision' WHEN 'result' THEN 'validation' ELSE 'awareness' END "
                "WHERE funnel_stage IS NULL OR funnel_stage = ''",
            ]
            for sql in sqls:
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
