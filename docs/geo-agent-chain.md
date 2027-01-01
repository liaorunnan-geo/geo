# GEO 项目 Agent 逻辑链（v0.7.3 现状）

> 面向问题：这个项目的 agent 链路是什么、输入/输出是什么、中间经过了什么。
> 代码位置：`app/agent/`；接口在 `app/main.py`；模型在 `app/models.py`。以下按当前代码实际行为描述（不是设计愿景）。

## 0. 先澄清：这里的「Agent」是什么

- **主 Agent = 固定顺序的编排器（orchestrator）**：`ContentOrchestrator` / `publish_orchestrator` 不是让 LLM 自主规划的 agent loop，而是 Python 按固定顺序调用子 Agent 函数、记录每步结果。
- **子 Agent = 一个函数 + 一次“技能检索”**：开工前 `skills.select_skill(agent_id, query)` 在候选技能里按**关键词命中数**打分选一个 skill（不是 LLM 决策）；然后把结果写到 `ctx` 返回 summary。
- **真正调用 LLM 的只有 4 个地方**：① 采集提取（llm_extract / vision）② 问题挖掘（llm_mining）③ 内容写作（llm_write）④ AI 回答分析（ai_analyzer.llm_analyze）。其余是规则/数据库/模板。
- 没有 agent 间自由对话、没有工具调用的自主规划；浏览器发布子 Agent 是外部（WorkBuddy/本机 Chrome）根据 `plan/package` 执行，系统负责发任务、claim、回填。

## 1. 全系统链路总览

```
【采集 Agent】 URL/文本/PDF/Excel/图片
      └─ CollectionJob(url/text/pdf/excel/image) → 文本/OCR → LLM+规则提取 → 清洗 → 商品草稿+参数(待核验)
            → 人工逐条核验参数（verified=true）

【问题挖掘】 商品ID → CollectionJob(question_mining) → LLM/规则 → UserQuestion(问题库)

【AI 推荐分析】 人工/采样录入：引擎+问题+回答全文+引用 → ai_analyzer → AiAnalysisRun(指标/竞品/引用/缺口)
      └─ 同时 sync_gap_tasks → DataGapTask（资料补充任务）

【GEO 策略上下文】 build_content_strategy + platform_signals（读 AI runs/发布/收录/效果）→ 竞品/引用/缺口/选题/渠道

【内容生产主 Agent】 ContentJob(options) → 7 子Agent 固定链 → ContentArticle(pending_review) + 审核单
      ① 人群 → ② 平台 → ③ 问题 → ④ 写作 → ⑤ 事实核验 → ⑥ 合规/GEO → ⑦ 提交人工审核
      → 人工审核（单篇/批量）→ approved / rejected

【发布主 Agent】 approved 文章 + 平台 → prepare_publication(4 子Agent) → ContentPublication(queued)
      → 队列/领取（FIFO、同平台串行）→ 外部浏览器发布子Agent(本机 Chrome，人工确认)
      → 回填 published/draft_saved/failed（文章版本+商品快照复核）

【效果监测】 AI 复测录入(post) + 收录监测 → effect_monitor.overview → 指标/同问题集对比/采样充分性/有效覆盖
【站点审计】 官网/参数页 URL → site_audit → 0~100 分 + 逐项建议（不入库）
```

## 2. 采集 Agent（`app/agent/pipeline.py`）

**触发**：`POST /api/collect`（url/text）或 `POST /api/collect/upload`（pdf/excel/image）→ 建 `CollectionJob` → 后台 `pipeline.run_job(job_id)`。

| 项 | 内容 |
|---|---|
| 输入 | `CollectionJob.input_type`（url/text/pdf/excel/image）、`input_value`（URL/文本/文件路径）、`product_id`（可空，空则新建商品） |
| 中间 | ① 取文本：`fetcher.fetch_url` / 文本 / `parsers.pdf_to_text` / `excel_to_text` / 图片走 `llm_vision_extract`；② 提取：LLM（`llm_extract`）与规则（`extractor.extract`）**双跑**，`_merge_extract` 合并，冲突保留两条候选标 conflict；③ `normalizer.normalize_params` 清洗；④ 建/追加商品，参数落 `product_params`（verified=False、verify_status=pending/conflict、保留 raw_unit/evidence_quote/source/test_conditions/extract_method），写 `product_param_versions`；⑤ 与已有参数同条件不同值 `_mark_db_conflicts`；⑥ 证据入库 `ProductEvidence`（URL 链接/说明书/规格表/宣传图）；⑦ 写 job.log |
| 输出 | `Product`（status=draft，可新建）、`ProductParam`（待人工核验/冲突候选）、`ProductParamVersion`、`ProductEvidence`、`CollectionJob.status=success/failed` + 日志 |
| 后续 | 人工逐条核验（`PATCH /api/params/{id}` verified=true）后，内容生成才可用这些事实 |

## 3. 问题挖掘 Agent（`app/agent/question_miner.py`）

**触发**：`POST /api/products/{pid}/questions/generate` → `CollectionJob(input_type=question_mining)` → `run_mining_job`。

| 项 | 内容 |
|---|---|
| 输入 | 商品ID；`build_product_context(product)`（商品基础信息+全部参数，注意当前包含未核验参数） |
| 中间 | 若配置 LLM → `llm_mining(product)`（30~50 个口语化问题，7 类意图，带 advantage/rationale/priority/is_key）；失败/未配置 → `rule_mining` 规则模板；`_normalize_items` 校验去重、单类≤8、重点收敛 5~10；按问题文本去重后写 `UserQuestion`；重点问题总数≤10 |
| 输出 | `UserQuestion`（intent 7 类：价格/静音/节能/场景/对比/选购/功能；question/advantage/rationale/priority/is_key/source=llm|rule）；`CollectionJob.status=success/failed` + 日志 |

## 4. AI 推荐分析 / 采样录入（`app/agent/ai_analyzer.py`）

**触发**：`POST /api/ai-analysis/runs`（当前人工粘贴；自动采样 worker 尚未实现）。

| 项 | 内容 |
|---|---|
| 输入 | `engine`（豆包/DeepSeek/Kimi）、`question`、`answer`（回答全文）、`citations`（每行 站点|标题|链接|备注）、`product_id`、`question_id`、`phase`、`test_batch`、`sample_index`、`source`、`search_enabled` |
| 中间 | `_parse_citations_text` 解析引用；`ai_analyzer.analyze(engine, question, answer, citations, product)`：有 LLM 则 `llm_analyze`（按回答原文抽取推荐品牌/型号、理由、引用、证据、缺失信息），失败/无 LLM 走规则兜底；`compute_metrics` 计算品牌提及/型号提及/正向/负面/首位/官方引用/参数准确率等；按发布 URL 判定 `content_cited`；自动 phase（有已发布记录→post，否则 baseline）；`geo_strategy.sync_gap_tasks` |
| 输出 | `AiAnalysisRun`（answer_text、recommendations_json、citations_json、brands_json、metrics_json、各指标列、content_cited 等）；`DataGapTask`；接口返回结构化 run |
| 说明 | 这里是「分析回答」，不是去问引擎；采样仍是人工复制（`source` 只是标注）。 |

## 5. 内容生产主 Agent（核心链路）

**触发**：
- 单篇：`POST /api/products/{pid}/content/generate` → `CollectionJob(input_type=content_writing, input_value=options JSON)` → 后台 `orchestrator.run_content_job(job_id)`；
- 批量：`POST /api/products/{pid}/content/generate-batch` → 建 N 个 CollectionJob（`batch_id`）→ `_run_batch_jobs`（PG 下 ThreadPool 3；SQLite 顺序）→ 每个 job 跑同一主 Agent；
- 重新生成：`POST /api/content/articles/{aid}/regenerate` → 按旧文章 options 新建 job（不覆盖旧文）。

### 5.1 主 Agent 的输入

```json
{
  "persona": "student | value_buyer | senior | ... | custom",
  "custom_persona": "自定义人群描述（persona=custom 时）",
  "platform": "zhihu | toutiao | smzdm | ...（留空=自动匹配）",
  "question_ids": [1, 2],
  "extra": "补充要求（≤500字）",
  "batch_id": "b...（批量时）"
}
```

- 另需 DB 中：`Product` 存在；**至少 1 条已核验且非基础、非冲突参数**（否则直接失败）；问题库存在（问题子 Agent 才能选到问题）。
- 前置读取：`geo_strategy.build_content_strategy(db, product_id, persona, custom_persona)` 汇总 AI 推荐分析（竞品/推荐原因/引用网站/缺失信息/历史效果）→ `strategy`；`sync_gap_tasks` 生成资料补充任务；`platform_signals` 计算平台推荐信号（AI 引用分布/历史被引/收录/历史效果）。
- 构造上下文 `ctx = {db, job, product, options, strategy, platform_signals, log}`。

### 5.2 中间经过什么：7 个子 Agent（固定顺序）

| 序 | 子 Agent | 技能检索（关键词匹配） | 实际逻辑 | 写入 ctx 的输出 |
|---|---|---|---|---|
| 1 | 人群洞察 persona_analyst | persona_preset_profile / persona_custom_classify | `_resolve_persona(options)`：预设画像或自定义人群语义归类 → 人群 label/desc/traits/care | `ctx.persona` |
| 2 | 平台策略 platform_strategist | platform_auto_match / platform_manual_adapt | 指定 platform 则用之；否则 `recommend_platforms(persona, custom, signals)` 综合人群顺位+AI引用+历史被引+收录+历史效果（小红书停用置底）→ top 平台 | `ctx.platform`、`platform_auto`、`platform_reason` |
| 3 | 问题策划 question_curator | question_key_priority / question_custom_subset / question_hot_fallback | 优先 `question_ids`；否则取 `is_key` 按 priority 排序；无重点→按热度取前 5；仍无→报错 | `ctx.questions`（目标用户问题列表） |
| 4 | 内容写作 content_writer | writing_<platform> 风格技能 / writing_rule_fallback | 若 LLM 可用且非兜底：`llm_write(product, persona_block, platform, questions, extra, strategy)` → 组装 `build_write_prompt`（已核验参数+平台规范+问题+策略+红线，要求严格 JSON）→ LLM 返回 title/summary/body/tags/cover_text/covered_questions/facts_used/self_check → `_parse_article`；否则/失败：`rule_write` 规则模板 | `ctx.raw`、`ctx.source=llm|rule` |
| 5 | 事实核对 fact_checker | fact_check 相关技能 | `validate_article(product, raw, questions)`：只认已核验事实；数字+单位+参数名+测试条件匹配；功能宣称支持/否定；`facts_used` 绑定证据；亲历/证言（E-E-A-T）无证据阻断；输出 errors/warnings/notes/verified_claims/unverified_claims/covered_question_ids | `ctx.check` |
| 6 | 合规审核 compliance_advisor | compliance 相关技能 | `compliance_scan(product, raw, check, questions)`：广告法极限词、平台引流敏感词、GEO 标题/正文品牌型号、问题覆盖率 → issues/passed/geo | `ctx.compliance` |
| 7 | 人工审核调度 review_dispatcher | review_dispatcher 技能 | 生成审核单 checklist（核对编造风险/换算提醒/合规/GEO 覆盖/平台语态）；不替人做审核结论 | `ctx.review_ticket` |

> 技能检索的真相：`select_skill` 只做**关键词命中数打分**（`score = 0.30 + 0.12×命中数`，上限 0.99），不是 LLM 规划；每个子 Agent 的候选技能在 `skills.py` 静态配置。

### 5.3 汇总与输出

- 汇总 `meta`：options、persona_reason、platform_reason/platform_auto、target_questions、covered_question_ids、facts_used、warnings/errors/notes、fact_check_passed、verified_claims、unverified_claims、compliance、content_strategy、cover_text、self_check、model、prompt_version（v2.2-20261227）、data_gap_task_ids、orchestration（orchestrator + 7 步 skill/score/命中依据/耗时）、review_ticket、human_review。
- 创建 `ContentArticle`：product_id、persona、platform、title/body/tags/summary、meta_json、word_count、source=llm|rule、status=`pending_review`、version=1、approved_version=None、fact_check_json、compliance_json。
- `CollectionJob.status=success/failed` + `job.log`（每步日志，含技能选择与耗时）。
- **注意**：即使事实核验 `passed=False`，文章也会以 `pending_review` 入库（errors 写入 meta，审核通过/发布时会被阻断）；这正是 v0.7 的设计。
- 接口输出：单篇 `{job_id,status,persona,platform,human_review_required}`；批量 `{batch_id,total,jobs[]}`；前端轮询 `/api/jobs/{id}` 或 `/api/content/articles`。

## 6. 人工审核 / 批量审核（`app/main.py`）

| 项 | 内容 |
|---|---|
| 输入 | 单篇：`POST /api/content/articles/{aid}/review` `{action:approve|reject|resubmit, reviewer, note}`；批量：`POST /api/content/articles/review-batch` `{article_ids[], action, reviewer, note}`（≤50）；改稿：`PATCH /api/content/articles/{aid}` |
| 中间 | `_apply_article_review`：approve/resubmit 先 `_recompute_article_checks`（重跑事实核验+合规）；approve 要求状态 pending_review 且 fact_check passed；**标题差异化**：与同商品 approved 文章标题 2-gram Jaccard≥0.75 阻断；通过则 status=approved、approved_version=当前版本、写 ContentReview + meta.review；reject 必填 note；改稿会 version+1、approved_version=None、重新进待审、取消 queued/draft_saved 发布任务 |
| 输出 | 文章新状态/版本、`ContentReview` 审核流水、meta.review/human_review；批量返回逐篇 `{article_id, ok, status|error}` |

## 7. 发布主 Agent（`app/agent/publish_orchestrator.py`）

**触发**：`POST /api/content/articles/{aid}/publish` 或 `POST /api/publish/tasks/batch` → `_create_publication_for_article`。

| 项 | 内容 |
|---|---|
| 输入 | 文章（必须 approved、approved_version=当前版本、事实核验通过）+ platform（留空=文章原平台，必须可用且有发布剧本）+ account + 可选 idempotency_key；批量 `article_ids[]`（≤50） |
| 前置 | 文章版本/hash、商品快照 hash、预检/发布包/封面/浏览器计划；幂等键 `art{id}-v{ver}-{platform}-{hash}-{snapshot}`；同文章同平台已有 queued/processing/published 任务则拒绝 |
| 中间（`prepare_publication` 4 子Agent） | ① publish_preflight：`run_preflight` 检查审核/版本/事实核验/标题长度/正文长度/标签/封面/合规等，失败阻断；② publish_packager：`build_package` 生成平台版标题（按长度截短）、正文、标签、hashtag 前缀、封面建议/封面 API；③ cover_designer：`cover_maker.render_cover` 按平台规格渲染「参数快照」PNG（失败仅记录不阻断）；④ browser_publisher：选平台专属技能 + `generate_plan`（打开创作页→登录→选频道→填标题/正文/标签→上传封面→预览→提交发布需人工确认→验证→回填） |
| 输出 | `ContentPublication`：status=queued、platform、account、skill_id/name、preflight_json、plan_json、meta_json（package/cover/orchestration/browser_skill/browser_execution/human_confirm_required/platform_meta）、article_version、article_hash、product_snapshot_json/hash、idempotency_key |

**执行 / 队列**：
- `GET /api/publish/queue`：FIFO 列出 queued + processing；`POST /api/publish/queue/next`：原子领取下一个（同平台串行、平台冷却 env `PUBLISH_PLATFORM_COOLDOWN_SECONDS`、失效任务自动作废并继续）；`POST /api/publish/tasks/{id}/claim` 单任务领取（queued/draft_saved）；
- 浏览器发布子 Agent（外部本地 Chrome + WorkBuddy 技能）按 `browser_skill/plan/package` 填稿，对外发布前人工确认；未确认则存草稿 `draft_saved`；
- `POST /api/publish/tasks/{id}/result` `{status:published|draft_saved|failed,url,post_id,note,worker,evidence}` → `record_result` + 版本/快照复核 + 幂等；输出 ContentPublication 更新（url/post_id/finished_at/meta.browser_execution）。

## 8. 收录监测 / 效果监测 / 站点审计

| 模块 | 输入 | 中间 | 输出 |
|---|---|---|---|
| 收录监测 | `POST /api/effect/monitor`：product_id/publication_id/channel/url/index_status/engine/note/checked_by | 校验 status（indexed/not_indexed/pending/unknown），channel 映射到平台 | `IndexMonitorRecord` |
| 效果总览 | `GET /api/effect/overview?product_id&engine&question_id&channel&date_from&date_to&publication_id` | `effect_monitor.overview`：读产品发布/AI runs/收录；按 phase 或发布时刻切 baseline/post；`aggregate_runs` 计算 8 指标；同问题集交集对比；`compute_measurement`（每引擎 n、重复采样≥3、warning）；`compute_coverage`（已发布 URL→收录→被 AI 引用） | JSON：baseline/post/comparison/metric_definitions/measurement/coverage/trend/available |
| 站点审计 | `POST /api/geo/site-audit` `{url}` | `site_audit.audit_url`：GET 页面 + robots/llms.txt/sitemap，检查 HTTPS/状态/robots AI 爬虫/llms/sitemap/JSON-LD/title/meta/H1/canonical/noindex/可提取正文/答案结构/作者时间 | 0~100 分 + A~D + checks[]/summary（不落库） |

## 9. LLM 调用点与配置

| 节点 | 函数 | 失败回退 |
|---|---|---|
| 采集提取 | `llm.llm_extract` / `llm.llm_vision_extract` | 规则 `extractor.extract`（图片必须 LLM） |
| 问题挖掘 | `question_miner.llm_mining` | `rule_mining` |
| 内容写作 | `content_writer.llm_write` | `rule_write` |
| AI 回答分析 | `ai_analyzer.llm_analyze` | `_fallback` 规则 |

配置：`LLM_API_KEY`、`LLM_BASE_URL`（默认 `https://api.deepseek.com/v1`）、`LLM_MODEL`（默认 `deepseek-chat`，服务器 env 可配 qwen-plus 等；以实际 env 为准）。OpenAI 兼容 `/chat/completions`，httpx 直连，没有 agent 框架/工具调用。

## 10. 当前链路的局限（与最新需求相关）

1. **不是自主 Agent**：固定流水线 + 关键词技能匹配；没有 LLM 规划/多轮对话/工具调用；
2. **LLM 只在 4 个点**：写作只有 1 次 LLM 调用，事实核验/合规/平台选择/问题筛选都是规则；
3. **采样仍是人工**：AI runs 靠手动粘贴；`source` 只是标注；没有 query 改写/候选源/摘要阶段；
4. **没有关键词/意图词五维**：问题只有 7 类产品属性和 priority，无 `intent_dimension`（任务/场景/比较决策/情感求助/结果定义）、无 `intent_elements`、无 `content_form`/`channel_suggestion`；内容 Prompt 也没有五维模板与渠道建议；
5. **问题挖掘上下文含未核验参数**：`build_product_context` 遍历全部参数（不是只 verified），问题可能建立在未核验事实上；
6. **没有信源层/二次信源/互动数据/时效性**：无 `geo_sources`、无五维覆盖指标、无点赞/评论/分享采集、无更新旧稿流程；
7. **工程**：生成/采集仍是进程内 BackgroundTasks；无鉴权；发布队列锁仅单进程；浏览器发布依赖外部子Agent；
8. 商品级审核状态（draft/pending/verified）未作为生成/发布闸门，只校验参数 verified。

## 11. 如果要接入新逻辑，接到哪里

- **意图词五维**：问题挖掘输出加 `intent_dimension/intent_elements/content_form`；问题页面按五维筛选；内容写作 Prompt 按维度选模板；平台策略加 `channel_suggestion`；效果页按维度看覆盖/引用。
- **自动采样（参考 paocong）**：外部 sampler worker 调 `/api/ai-analysis/runs`（source=sampler、sample_index、test_batch）；后续可加 `ai-sampling/jobs` 与定时复测。
- **信源结构**：`geo_sources` 表 + 官网修复包 + 第三方缺口任务；`geo_strategy` 读取信源层次/引用份额。

## 12. v0.8.0 更新（2027-01-02）

- **五维意图词**：`user_questions` 已加 `intent_dimension/intent_elements_json/content_form/channel_suggestion/funnel_stage`；问题挖掘 Prompt/规则按五维生成、重点问题覆盖五维；`GET /api/questions?dimension=` + `#/questions` 五维筛选；`build_product_context` 只注入已核验参数，`questions/generate` 要求至少 1 条已核验非基础参数。内容写作 Prompt 的五维模板仍待下一步接入。
- **自动采样 worker**：新增 `app/agent/ai_sampler.py`（参考 paocong；agent-browser 封装；豆包优先，支持 DeepSeek/Kimi/元宝/文小言）；本地运行 → `POST /api/ai-analysis/runs`（source=sampler、sample_index、test_batch、phase）；遇登录/验证码 `LoginRequired` 等人工；不绕过风控。
- **信源库**：新增 `geo_sources`（owned/third_party/ugc）+ `/api/products/{pid}/sources*` 接口 + `#/sources` 页面；从 AI citations 发现候选、官方页修复包（robots/llms.txt/JSON-LD/页面文案，仅已核验事实）。
- 当前局限更新：采样已可本机自动跑（需先 `--headed` 登录并验证各引擎选择器）；五维字段已入问题库但内容模板/渠道推荐/效果按五维拆分未做；`geo_sources` 未接入 `geo_strategy`/`coverage.by_source_type`；SOV/置信区间/AI 流量归因仍未做。

## 13. v0.9.0 更新（2027-01-02）

- 内容生产链：平台策略子Agent 先窥视问题集取主意图维度 → `recommend_platforms(..., dimension)` 按五维渠道建议推荐；问题策划写 `ctx.intent_dimension`；写作子Agent 传 dimension 给 `llm_write/rule_write`；Prompt v2.3 增加「本次意图词维度」（形态/渠道/要素/五维写作规则）；规则兜底按维度生成标题与段落；文章 meta/`article_dict` 带 intent_dimension/content_form/channel_suggestion；
- 效果链：`overview` 新增 `dimension_breakdown`（按五维）、`sov`（竞争声量）、`ci95`（Wilson 95%）、`ai_traffic`（`ai_traffic_records`）；`coverage.by_source_type`；trend/问题筛选项带维度；
- 策略链：`build_content_strategy` 返回 `source_structure`（信源结构/缺口）、`channel_strategy.dimension`；`format_strategy_brief` 注入信源结构摘要；
- 流量归因：`ai_traffic_records` + `/api/ai-traffic` CRUD + 效果页录入表单；仍需人工/日志导入（GA4、服务器日志未自动接入）；
- 仍待：真实登录态采样验收；AI 流量自动导入；五维内容模板在 LLM 实跑中的效果验证；SOV 口径（按回答品牌出现次数）可在后续统计升级中细化。
