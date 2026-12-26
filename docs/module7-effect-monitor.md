# 模块七：GEO 效果监测与反馈优化（v0.7）

> 把「采集 → 知识库核验 → 问题挖掘 → AI 基线 → 竞品/引用/缺口 → 策略 → 生成 → 事实核验 → 审核 → 发布 → 收录监测 → AI 复测 → 发布前后对比 → 下一轮优化」串成可度量闭环。
> 入口：`#/effect`（前端「效果监测」）；接口：`GET /api/effect/overview`、`POST/GET/DELETE /api/effect/monitor`。

## 1. 数据模型

| 表 / 字段 | 说明 |
|---|---|
| `ai_analysis_runs.phase` | `baseline` 基线（发布前） / `post` 发布后复测 / `adhoc`；未显式指定时有已发布记录则自动 `post`，否则 `baseline` |
| `ai_analysis_runs.question_id` | 关联用户问题库问题（显式传入或按问题文本模糊匹配） |
| `ai_analysis_runs.test_batch` | 同一轮测试批次（可选） |
| `ai_analysis_runs.metrics_json` + 冗余列 | 7 项指标 + 我方内容引用标记、参数陈述计数等 |
| `index_monitor_records` | 收录监测：商品/发布任务/渠道/链接/收录状态(`indexed`/`not_indexed`/`pending`/`unknown`)/引擎/备注/检查人/时间 |
| `data_gap_tasks` | 资料补充任务：来自 AI `missing_info` 与冲突参数；状态 `open`/`in_progress`/`resolved`/`ignored` |

## 2. 指标与计算公式（`effect_monitor.METRIC_DEFS`）

| 指标 | 计算公式 | 有效样本 |
|---|---|---|
| 品牌提及率 | 回答出现目标品牌的样本数 ÷ 有效样本数 | 选中的 AI 分析记录条数 n |
| 商品型号提及率 | 回答出现目标型号（整词边界匹配，AB12 ≠ AB123）的样本数 ÷ n | n |
| 正向推荐率 | 对目标型号有正向推荐且无负面的样本数 ÷ n | n |
| 负面提及率 | 对目标型号有负面表述的样本数 ÷ n | n |
| 首位推荐率 | 推荐列表第一名是目标型号的样本数 ÷ n | n |
| 官方内容引用率 | 至少引用 1 条官方来源（官网/官方旗舰店等）的样本数 ÷ n | n |
| 我方内容引用率 | 引用了我方已发布内容链接（按发布任务 URL 匹配）的样本数 ÷ n | n |
| 商品参数准确率 | 目标型号相关参数陈述中与已核验知识库一致的数量 ÷ 参数陈述总数 | 参数陈述总数（无陈述时为空，不参与计算） |

## 3. 发布前后对比（同一问题集）

- 切分时点：优先用所选发布任务的发布时刻（`publication_id`）；否则按渠道取该渠道最早发布时刻；否则取商品最早发布时刻；显式 `phase` 优先于按时点自动切分。
- 对比样本：只取**基线、发布后都出现过的问题**（交集 `matched_question_count`），避免拿不同问题硬比。
- 输出：`baseline` / `post` 的指标与样本量、`delta`（发布后 − 基线，百分比点）、`trend`（逐条记录指标）、可用筛选项。
- 筛选维度：`product_id`（必填）、`engine`（AI 平台）、`question_id`（问题）、`channel`（渠道）、`date_from` / `date_to`（AI 分析时间范围）、`publication_id`（具体发布任务）。

## 4. 闭环与平台推荐

- `geo_strategy.platform_signals()` 汇总：AI 引用来源分布、历史内容被引用次数、渠道收录情况（收录/未收录）、历史发布效果（该平台发布前后目标型号正向推荐率差）。
- `content_writer.recommend_platforms()` 综合这些信号与人群顺位基础分；无历史数据时冷启动沿用原规则；已停用渠道（小红书）永远不参与自动首选。
- `build_content_strategy()` 把竞品、竞品被推荐原因、AI 引用文章、缺口、历史效果转成选题与渠道策略，注入内容生成 Prompt 与文章 meta。
- 缺口 → `data_gap_tasks` 资料补充任务；内容生成 Prompt 明确禁止编造缺失卖点。

## 5. 前端页面（`#/effect`）

- 筛选栏：商品 / AI 平台 / 消费者问题 / 渠道 / 发布任务 / 发布时间起止。
- 指标卡 + 对比表：每个指标显示公式、有效样本说明、基线 / 发布后 / 变化。
- 收录监测表：记录新增与删除。
- AI 复测趋势表：逐条显示阶段、引擎、问题与各项指标。
