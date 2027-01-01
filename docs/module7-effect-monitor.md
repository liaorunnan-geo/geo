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

## 6. 测量修复：重复采样、来源标注、有效覆盖、站点审计（v0.7.3，2027-01-02）

### 6.1 重复采样与采样元数据

- `ai_analysis_runs.sample_index`（迁移已加列，默认 1）：同问题 × 同引擎 × 同阶段的第几次重复采样；
- `POST /api/ai-analysis/runs` 支持 `source`（`browser` / `api` / `manual`）、`search_enabled`（不再写死 True）、`sample_index`（1~99）；`GET` 返回上述字段；
- AI 推荐分析录入弹窗新增「采样来源 / 第几次重复采样 / 测试批次 / 开启联网搜索」，并提示每问题每引擎每阶段至少 3 次重复采样；
- 效果页新增「采样充分性（重复采样）」卡片：按引擎统计基线/发布后样本量；`measurement.comparison.repeats_ok` 仅当配对问题集中每个引擎的基线与复测样本均 ≥3 时为 true；否则返回 `warning`（「重复采样不足…」），避免用单次回答判定 GEO 效果；
- `trend` 每条新增 `sample_index` / `source`，趋势表新增「采样」列。

### 6.2 有效覆盖（替代只看发布篇数）

- `overview` 新增 `coverage`：`{published_count, indexed_count, cited_count, index_rate, citation_rate, by_platform, urls, note}`；
- 口径：已发布且有链接的 URL 为分母（同一 URL 去重）；收录状态取最近一条收录监测记录（`indexed/not_indexed/pending/unknown/unmonitored`）；被 AI 引用 = 任一 AI 分析记录的引用链接按域名/路径匹配到该已发布 URL；
- 效果页新增「有效覆盖（发布 → 收录 → 被 AI 引用）」卡片及分平台表；
- 回归：`tests/test_geo_measurement.py` 覆盖 3 次重复采样达标、采样字段入库、单次采样触发 warning、收录/引用覆盖计数。

### 6.3 站点 / 官方页 GEO 就绪度审计

- 新增 `app/agent/site_audit.py` 与 `POST /api/geo/site-audit`（请求 `{url}`）；
- 只读检查：HTTPS、HTTP 2xx、robots.txt 是否放行主流 AI 爬虫（GPTBot / OAI-SearchBot / ChatGPT-User / PerplexityBot / Google-Extended / Bytespider / CCBot / ClaudeBot / Baiduspider / Applebot-Extended）、llms.txt、sitemap.xml、JSON-LD 关键类型（Product / FAQPage / Article / Organization / HowTo / Review 等）、title / meta description / H1 / canonical、noindex、可提取正文量、答案结构（H2/H3、列表、表格、FAQ）、作者/时间信号；
- 输出 0~100 分、A~D 等级、逐项 status（pass/warn/fail/info）、详情与整改建议；拒绝 localhost/内网 IP；
- 效果页新增「站点 / 官方页 GEO 就绪度审计」卡片，输入官网/官方参数页 URL 即可审计；
- 回归：`tests/test_site_audit.py`（全通过 100 分、GPTBot 被禁、noindex、无 JSON-LD、内网 URL 400、抓取失败）。

## 7. v0.9：置信区间、SOV、五维拆分、AI 流量归因（2027-01-02）

- **Wilson 95% 置信区间**：`aggregate_runs` 新增 `ci95`（7 个比例指标 + param_accuracy）；效果页对比表每个比率下显示 `95%CI`；
- **竞争声量 SOV**：`compute_sov(runs, product)`：目标品牌提及次数 ÷（目标品牌提及 + 竞品品牌出现次数，按 run 去重）；`overview.sov = {baseline, post, comparison{baseline,post,delta}}`；效果页新增 SOV 卡片（含竞品 Top）；
- **按五维意图词拆分**：`overview.dimension_breakdown = {by_dimension:{baseline,post,comparison}, question_counts, labels, note}`；AI 记录按 `question_id` 或问题文本匹配归类（未匹配 unknown）；效果页新增五维拆分表（问题数、n、型号提及/正向/我方引用 基线→发布后+delta）；trend 每条带 `intent_dimension(_label)`；问题下拉带五维标签；
- **AI 流量/转化归因**：新表 `ai_traffic_records`（product_id/engine/referrer/traffic_date/visits/leads/orders/revenue/note）；接口 `POST /api/ai-traffic`、`GET /api/ai-traffic?product_id=&engine=&date_from=&date_to=`、`DELETE /api/ai-traffic/{id}`；`overview.ai_traffic` 输出 totals（访问/线索/订单/收入/线索率/线索→订单率）、by_engine、records（沿用 overview 时间筛选）；效果页新增录入表单与记录表；
- **coverage.by_source_type**：`compute_coverage(..., sources)` 按 `geo_sources` 匹配 publication_id/URL 归类 owned/third_party/ugc（未登记默认 ugc），输出各类型发布/收录/引用/率；
- 测试：`tests/test_v09_geo_metrics.py::test_effect_dimension_sov_ci_and_traffic`、`test_sov_wilson_and_coverage_by_source_type_units`；全量 **88 passed**。
