# v0.7 数据库迁移方案（PostgreSQL / SQLite 通用，保留现有数据）

> 脚本：`app/migrate.py`（`run_migrations(engine)`）。应用启动时自动执行（幂等），也可手动 `python -m app.migrate`。
> 不删除、不重命名任何现有列/表；只做新表创建、新列追加、历史数据回填。

## 1. 变更清单

### 新表（`Base.metadata.create_all` 自动创建）
- `product_param_versions`：参数版本历史（新增/修改/删除/核验/冲突快照）
- `data_gap_tasks`：资料补充任务（来自 AI `missing_info` 与冲突参数）
- `index_monitor_records`：收录监测记录

### 旧表加列（`ALTER TABLE ... ADD COLUMN`，逐列检查已存在则跳过）

| 表 | 新增列 |
|---|---|
| `product_params` | `raw_unit`, `evidence_quote`, `extract_method`, `verify_status`, `conflict_flag`, `conflict_detail`, `version` |
| `content_articles` | `version`, `approved_version`, `fact_check_json`, `compliance_json` |
| `content_publications` | `article_version`, `article_hash`, `product_snapshot_json`, `product_snapshot_hash`, `idempotency_key`（唯一索引 `uq_content_publications_idempotency_key`） |
| `ai_analysis_runs` | `question_id`, `phase`, `test_batch`, `brand_mentioned`, `model_mentioned`, `positive_recommendation`, `negative_mentioned`, `first_recommendation`, `official_cited`, `content_cited`, `param_accuracy`, `metrics_json` |

## 2. 历史数据回填

| 表 | 回填规则 |
|---|---|
| `product_params` | `verified=TRUE` → `verify_status='verified'`，其余 `'pending'`；`raw_unit` 空则取 `unit`；`extract_method` 空则 `'manual'`；`version` 空/0 → 1 |
| `content_articles` | `version` → 1；`status='approved'` 且 `approved_version` 为空 → `approved_version=version`；`fact_check_json`/`compliance_json` 空 → `'{}'` |
| `content_publications` | `article_version` → 1；`article_hash`/`product_snapshot_hash` 空 → `''`（旧任务哈希为空时跳过 hash 校验，按版本校验）；`idempotency_key` 保持 `NULL`（唯一索引对 NULL 不冲突） |
| `ai_analysis_runs` | `phase` 空 → `'baseline'`；`test_batch` → `''`；`metrics_json` → `'{}'`；指标列默认 `FALSE/NULL` |

## 3. 执行步骤

```bash
# 1) 迁移前备份（生产 PostgreSQL）
pg_dump "$DATABASE_URL" -Fc -f geo_before_v0.7.dump
# 2) 手动迁移（或直接重启服务，启动时自动执行）
python -m app.migrate
# 3) 校验
python -m pytest tests/test_migration.py -q
```

## 4. 兼容与注意事项

- PostgreSQL：`BOOLEAN DEFAULT FALSE`、`ALTER TABLE ... ADD COLUMN` 均在线可用；SQLite 同样支持（本地测试已覆盖）。
- 旧 `approved` 文章在新规则下需通过结构化事实核验才能发布：`POST /publish` 时会按当前已核验知识库重新核验，未通过会返回 400 并提示原因（不会直接改历史数据）。
- 回滚：本次只增不改，回滚代码到 v0.6 可继续运行（旧代码忽略新增列）；如需彻底清理可手动 `DROP INDEX uq_content_publications_idempotency_key` 并删除新增表/列（请先备份）。
