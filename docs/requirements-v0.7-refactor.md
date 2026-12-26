# GEO v0.7 重构需求文档（采集准确性 / 知识库可信 / 事实核验 / 发布一致性 / AI 指标 / 内容策略 / 平台推荐 / 效果监测）

> 编写时间：2026-12-26（先于代码修改）。原则：保留现有功能，在现有代码基础上重构优化；全量本地验证后上传代码。

## 0. 背景与总目标

现有系统（v0.6.0）已跑通：商品采集 → 知识库 → 问题挖掘 → AI 推荐分析 → 多 Agent 内容生产 → 人工审核 → 浏览器发布。
本轮回炉解决 8 类核心问题，优先保证**商品数据准确性、内容真实性、发布版本一致性**，再补齐 **GEO 效果监测与反馈闭环**。

## 1. 商品信息采集模块（extractor.py / normalizer.py / pipeline.py）

| 编号 | 需求 | 验收点 |
|---|---|---|
| 1.1 | 否定语义不误提功能 | 「不支持遥控 / 无定时 / 不具备摇头」不得提取为「支持」；应提取为「不支持」并保留原文证据 |
| 1.2 | 售价 / 电费 / 优惠金额区分 | 「一个夏天电费 0.69 元」不得成为售价；「原价 299、售价 199、优惠 50 元」售价应取 199（现价优先、原价/优惠/电费不当售价） |
| 1.3 | 总档位 vs 测试档位 | 「1 档噪声 26.6dB，共 12 档」→ 风速档位=12 档，且该条噪声测试条件=1 档；不得把「1 档」当总档位；只有测试档位无总数时不提取风速档位 |
| 1.4 | 原始参数单位 / 测试条件 / 数据来源 / 原文证据全保留 | 参数落库保留 raw_unit、unit、test_conditions、source、source_url、evidence_quote、extract_method |
| 1.5 | 同参数多测试条件并存 | 「低档噪声 26dB、高档噪声 55dB」落库两条，不去重、不覆盖；同条件同值才去重 |
| 1.6 | LLM 与规则冲突：标记待人工核验，禁止覆盖 | 同一（类别+参数名+测试条件）LLM 与规则值不同 → 两条候选均保留并标 conflict（待人工核验），不静默采用 LLM 覆盖规则 |

## 2. 商品知识库模块

| 编号 | 需求 | 验收点 |
|---|---|---|
| 2.1 | 参数版本管理 | `product_params.version` + `product_param_versions` 历史表；新增/修改/删除/基础信息同步均记版本快照，可查 `/api/params/{id}/versions` |
| 2.2 | 参数修改后自动重置人工核验 | 编辑任意数据字段 → verified=False、verify_status=pending、version+1；仅切换 verified 不触发重置 |
| 2.3 | 基础信息与参数表同步（修改 + 清空） | PATCH 商品基础信息同步「基础信息」参数（改值/清空删行）；编辑/删除基础参数反向同步商品字段；清空会删除对应参数并留版本记录 |
| 2.4 | 每条参数可追溯原始证据 | 新增/修改参数必须提供 source / source_url / evidence_quote 至少一项，否则 400；响应包含 evidence_quote/raw_unit/source_url |
| 2.5 | 数据冲突检测 | 同商品同（类别+参数名+测试条件）出现不同值/单位 → 自动标冲突（两条都标 conflict、verified=False），提供冲突检测/列表接口；不同测试条件不冲突 |
| 2.6 | 正式内容生成只能用已核验事实 | 生成接口要求至少 1 条非基础参数已核验；LLM 上下文、规则模板、事实核验均只使用 verified=True 参数；未核验参数不出现、不被引用 |

## 3. 事实核验重构（content_writer.validate_article）

按 **商品型号 + 参数名称 + 参数值 + 单位 + 测试条件 + 证据来源** 六维结构化核验：
- 不再把用户问题里的数字当商品事实（问题中的「200 元预算」不能为文章「售价 200 元」背书）。
- 数字必须同时匹配：单位族（单位换算仅限同类：mm/cm、W/kW 等）→ 参数名线索（若上下文有）→ 数值 → 测试条件（若上下文有）→ 关联已核验参数的证据（param_id/source/evidence_quote）。
- 失败用例（必须拦截）：知识库已核验「功率 15W、售价 199 元」，问题「200 元以内」，文章写「噪声 15dB」「售价 200 元」→ 原实现错误通过，新实现必须两条都判失败（15 不是噪声值、200 不是核验售价）。
- 通过用例：文章写「功率 15W、售价 199 元、一档噪声 26.6dB（知识库已核验同条件）」→ 通过并绑定证据。
- 功能宣称（遥控/定时/摇头/智能/能效/电机等）必须能在已核验事实找到支持（值不等于「不支持/无」）；未核验或相反 → 风险。
- 输出结构化结果：`passed` / `errors`（阻断发布）/ `warnings` / `notes`（电费换算等推导提醒）/ `facts_used`（每条含 param_id、model、key、value、unit、test_conditions、source、evidence_quote、verified）/ `verified_claims` / `unverified_claims`。
- 未通过事实核验：审核通过接口拒绝、发布创建/预检拒绝、正式发布前校验拒绝。

## 4. 文章审核与发布模块

| 编号 | 需求 | 验收点 |
|---|---|---|
| 4.1 | 文章版本号 | `content_articles.version` 从 1 递增，`approved_version` 记录通过审核的版本，接口返回 |
| 4.2 | 改稿自动重检 | PATCH 标题/正文/摘要/标签任一实质变化 → version+1，自动重新执行 validate_article + 合规审核，结果写库 |
| 4.3 | 原审核结果自动失效 | 改稿后 status=pending_review、approved_version=None，留审核流水（resubmit） |
| 4.4 | 发布任务绑定版本与商品快照 | `content_publications` 存 article_version、article_hash、product_snapshot_json、product_snapshot_hash；创建时从已审核版本与当前已核验商品数据生成 |
| 4.5 | 改稿使旧任务失效 | 文章修改后 queued、draft_saved 任务全部 canceled；并留原因 |
| 4.6 | processing 最终发布前复核版本 | claim / result 前校验文章版本、hash、approved 状态、事实核验、商品快照 hash 一致；不一致 → 任务作废并返回 409 |
| 4.7 | 幂等与并发控制 | 发布任务 idempotency_key 唯一（重复创建返回同一任务，不新建）；claim 用条件 UPDATE 原子抢占（并发只有一个成功）；result 回填幂等（已发布重复同结果返回原任务，不同结果 409），并发仅一个成功 |
| 4.8 | 封面价格修复 | 「199-299 元」→ 显示「199-299」（不得 199299）；「面议 / 议价 / 暂无报价」→ 显示「面议」等原文（不得 0 元） |

## 5. AI 推荐分析模块（ai_analyzer.py）

分别统计并落库（run 级）与聚合（summary）：
- 品牌提及率：回答出现品牌名 / 有效样本
- 商品型号提及率：回答出现目标型号（边界匹配，AB12 ≠ AB123） / 有效样本
- 正向推荐率：对目标型号有正向推荐且无负面 / 有效样本
- 负面提及率：对目标型号负面提及 / 有效样本
- 首位推荐率：推荐列表第一名是目标型号 / 有效样本
- 官方内容引用率：至少引用 1 条官方来源 / 有效样本
- 商品参数准确率：目标型号相关参数陈述正确数 / 参数陈述总数（无陈述 → 无有效样本）
- 反例：目标「美的 AB12」，回答「不推荐美的 CD34」→ 仅品牌提及=True；型号提及 / 正向推荐 / 首位推荐 / 负面提及（针对目标）均=False。
- 引用来源：只以录入的原始回答与真实引用清单为准；LLM 自行生成的链接/条目一律丢弃，不进入引用统计；summary 输出每个指标公式与有效样本量。

## 6. 内容生产策略（打通内容生成 ↔ AI 推荐分析）

内容生成前由 `geo_strategy.build_content_strategy` 汇总注入：
1) 已核验商品知识库；2) 消费者问题；3) AI 当前推荐竞品；4) 竞品被推荐原因；5) AI 实际引用网站/文章；6) 我方缺失公开信息（生成资料补充任务 DataGapTask）；7) 历史发布实际效果。
- 生成文章 meta 写入 `content_strategy`（竞品/原因/引用/缺口/历史效果/选题/渠道策略）。
- 缺失证据的卖点只能生成「资料补充任务」，Prompt 明确禁止编造；资料补充任务可查询/更新状态。
- 发布渠道策略结合平台推荐算法（见第 7 节）。

## 7. 平台推荐算法改进

`recommend_platforms` 从固定顺位打分 → 综合：人群顺位基础分 + AI 实际引用来源分布 + 历史内容被引用次数 + 渠道收录情况 + 历史发布效果 + 是否允许发布。
- 无历史数据（冷启动）时与原规则一致。
- 已停用渠道（小红书）不得成为自动首选（置底且 recommended=False、disabled=True）。
- 接口 `/api/content/recommend?persona=&product_id=` 与自动平台选择均使用新算法；返回分数与信号分解便于审计。

## 8. 新增模块七：GEO 效果监测与反馈优化

- 完整闭环：建品→核验→挖题→AI 基线→竞品/引用/缺口→策略→生成→事实核验→人工审核→发布→收录监测→AI 复测→发布前后对比→下一轮优化。
- 数据：AiAnalysisRun 增加 question_id / phase(baseline/post) / test_batch；IndexMonitorRecord 收录监测（渠道/链接/收录状态/引擎/备注/时间）；DataGapTask 资料补充任务。
- 新页面「效果监测」（#/effect）：按商品、AI 平台、问题、发布时间、渠道筛选；展示品牌提及率/型号提及率/正向推荐率/负面提及率/首位推荐率/官方引用率/我方内容引用率/参数准确率；基线 vs 发布后（同一问题集交集）对比及变化趋势；每个指标展示公式与有效样本量。
- API：`GET /api/effect/overview`、`POST/GET/DELETE /api/effect/monitor`、`GET /api/products/{id}/content-strategy`、`GET /api/products/{id}/gap-tasks`、`PATCH /api/gap-tasks/{id}`。

## 9. 数据库迁移方案（保留现有数据）

- 采用应用启动时幂等迁移 `app.migrate.run_migrations(engine)`（同时提供 `python -m app.migrate` 手动执行），兼容 PostgreSQL 与 SQLite：
  - 新表：`Base.metadata.create_all` 创建 `product_param_versions`、`data_gap_tasks`、`index_monitor_records`。
  - 旧表加列：`ALTER TABLE ... ADD COLUMN`（逐列检查 information_schema / PRAGMA，已存在跳过，可重复执行）。
  - 回填：`product_params.verify_status` 按 verified 回填；`raw_unit` 回填 unit；`version` 回填 1；`content_articles.version/approved_version` 回填 1；`ai_analysis_runs.phase` 回填 baseline；旧发布任务 article_version=1，hash 为空时跳过 hash 校验（兼容旧任务）。
  - 索引：`content_publications.idempotency_key` 唯一索引（唯一索引名建前检查存在性；历史 NULL 不冲突）。
- 不删除、不重命名任何现有列；所有既有记录保留。

## 10. 测试与验收

- 使用 `pytest` + FastAPI TestClient + 临时 SQLite；覆盖上述 1~8 全部条目与迁移脚本。
- 产出修改前后对比结果（见 `records/20261226-*.md`），本地全量测试通过后提交并推送 GitHub。

## 11. 实施与验收结果（2026-12-26）

- 代码已按本需求完成重构并保留原功能；详细对比见 `records/evidence/20261226-v07-before-after.md` 与 `records/20261226-GEO项目v0.7重构与效果监测.md`。
- 自动化回归（`python -m pytest tests -q`）：**44 passed**。
  - 一：`tests/test_collect_quality.py`（8）
  - 二：`tests/test_knowledge_base.py`（6）
  - 三：`tests/test_fact_check.py`（10）
  - 四：`tests/test_article_publish.py`（6）
  - 五：`tests/test_ai_analyzer.py`（6）
  - 六/七：`tests/test_strategy_platform.py`（4）
  - 八：`tests/test_effect_monitor.py`（3）
  - 迁移：`tests/test_migration.py`（1）
- 本地启动服务并截图验证：效果监测页 `#/effect`（筛选、指标卡、对比表、收录监测）与内容生产页渲染正常。
