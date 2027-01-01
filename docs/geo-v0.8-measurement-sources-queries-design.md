# 设计：国内 AI 采样（参考 paocong）+ 真实问题来源 + 信源结构（v0.8 草案）

> 范围：只覆盖国内 AI 引擎/国内搜索与平台；不接 ChatGPT/Perplexity/Google AI。
> 参考仓库：`https://github.com/liaorunnan/paocong`（已克隆到工作区 `paocong/`）。
> 现状：v0.7.3 已具备手工录入的采样字段（`sample_index/source/search_enabled`）、重复采样提示、有效覆盖、站点审计；但采样仍靠人工复制粘贴，测量不成立。
> **实施状态（2027-01-02，v0.8.0）**：五维意图词字段与问题生成（§2）、国内 AI 采样 worker（§1，`app/agent/ai_sampler.py`，豆包优先）、信源库与官方修复包/引用候选（§3，`geo_sources`）已落地；指标升级与 AI 流量归因（§4）尚未做。详见 `docs/module9-ai-sampler.md`、`docs/module10-source-registry.md`、`docs/module2-question-mining.md` §7。

## 0. 三个模块与实施顺序

| 顺序 | 模块 | 解决什么 | 主要产物 |
|---|---|---|---|
| 1 | 国内 AI 采样 worker（参考 paocong） | 采样自动化、每引擎每题 N≥3、基线/复测可重复 | `tools/ai_sampler/` + 采样任务 API/页面 + 收录/引用核验 |
| 2 | 真实问题来源采集 | 问题库不是 LLM 反推，而是真实需求 | 百度/Bing/360 下拉 + 平台导入 + AI fan-out → `query_signals` / `user_questions` + 问题页面板 |
| 3 | 信源结构（官方自有 + 第三方） | 只发 UGC 不被 AI 当权威源 | `geo_sources` 信源库 + 官方页修复包 + 第三方缺口任务 + 引用分类 |
| 4 | 指标升级（P1） | 从「百分比」到可判断的统计结论 | SOV、平均位次、情感分级、引用份额、置信区间/显著性、AI 流量归因 |

---

## 1. 国内 AI 采样 worker（参考 paocong）

### 1.1 从 paocong 直接复用的部分

| paocong 文件 | 可复用能力 | 迁移到 GEO 的方式 |
|---|---|---|
| `backend/browser.py` | `agent-browser` CLI 封装：`locate_browser()`、`Browser` 类（`--session --json`、`--profile` 持久登录、`--headed`、viewport、`open`、`eval -b` 执行 JS、`screenshot`、超时/取消清理） | 新建 `tools/ai_sampler/browser.py`，同样以参数列表调用 `agent-browser`，独立 session/profile，不把网页内容拼接进命令 |
| `backend/deepseek_web.py` | DeepSeek `/v1/tools/` 的 Search / Fetch：搜索、抓取正文、处理 httpx 错误/超时 | 用于**收录与引用核验**：搜精确 URL/标题、Fetch 验证可读性；也可用于页面内容比对 |
| `backend/config.py` | `load_key()`（env 优先 + Windows DPAPI）、数据目录、headless 判断 | 采样 worker 的密钥/配置与数据目录约定；密钥只来自 env/DPAPI，不进仓库、不传给浏览器子进程 |
| `backend/main.py` + `backend/storage.py` | 本机服务、任务列表/创建/停止、X-Collector 本地校验、进度轮询、任务落盘与恢复 | 采样任务模型/进度/停止：先本地 worker CLI，后接 GEO 的 sampling job API |
| `README.md` 实测经验 | 浏览器会遇验证码/登录/人机验证；人工完成后自动继续；单进程/独立 profile；单任务串行 | 采样遇到登录/验证码：暂停等人工处理，不绕过；同引擎串行；不并发同一账号 |

### 1.2 为什么放本地 worker 而不是直接把浏览器塞进云端 GEO 服务

- 国内 AI 引擎网页端需要登录态（豆包/元宝/Kimi/文小言等），生产 GEO 服务在腾讯云服务器，没有可信的登录 profile；
- 参考 paocong：Windows 本机工作台使用独立 Chrome profile、有头模式、人工处理验证码；服务器只做 API/数据/分析；
- 架构：**本机 sampler worker**（agent-browser + 持久 profile）→ 调用 GEO API 入库 → 云端 `#/effect`/`#/ai-analysis` 展示；
- 后续若要云端无人值守，再在服务器加 headless Chrome + 独立 profile（仍受登录/风控约束），或接各引擎官方 API（目前国内多数无联网搜索 API 或需申请）。

### 1.3 国内引擎覆盖（第一批）

| 引擎 | 入口（需实测核对） | 备注 |
|---|---|---|
| 豆包 | `doubao.com` 网页对话 | 字节生态；与头条内容存在协同 |
| DeepSeek | `chat.deepseek.com` | 需开启联网搜索 |
| Kimi | `kimi.com` / `kimi.moonshot.cn` | 需开启联网搜索 |
| 腾讯元宝 | `yuanbao.tencent.com` | 混元 + DeepSeek 双模型，需固定记录所用模型 |
| 文小言（百度） | 百度文小言网页/APP | 与百度搜索生态相关 |
| 通义千问（可选） | `tongyi.aliyun.com` | 第二批 |

每个引擎一个 adapter，配置：入口 URL、新建对话、输入框、发送、流式结束判定、回答文本提取、引用/来源链接提取、错误/登录/验证码判定；DOM 变化时只改 adapter。

### 1.4 采样流程（任务矩阵）

- 任务维度：`product_id × question_ids × engines × repeats(N=3) × phase(baseline/post) × test_batch`；
- 对每个（引擎 × 问题 × 序号）：打开新对话 → 开启联网搜索 → 输入问题 → 等回答完成 → 提取**回答全文 + 引用链接 + 截图** → 调 `POST /api/ai-analysis/runs` 入库；
- 入库字段：`engine`、`question_id`、`phase`、`test_batch`、`sample_index`、`source="sampler"`（需扩展允许值）、`search_enabled`、`sample_meta`（新增：profile、模型/入口、UA、地区、语言、开始/结束时间、耗时、截图路径、抽取器版本、是否重试）；
- 失败单独入库/记录：`login_required`、`captcha`、`timeout`、`selector_changed`、`empty_answer`；失败样本不计入分母，但要在采样报告里显示失败率；
- 限速：同引擎串行、每题间隔 10~30s、每日上限；两引擎可并行（不同 profile）但默认保守；
- 人工闸门：遇到登录/验证码/风控 → 暂停并提示人工完成；不得自动打码/绕过；
- 证据：回答原文 + 截图 + 引用列表存 `records/evidence/sampling/<batch>/` 或 worker 数据目录，DB 只存路径/摘要。

### 1.5 收录 / 引用核验

- 收录：对每个已发布 URL，用 DeepSeek Search API 精确搜索（URL/标题）+ Fetch 验证可读；百度/Bing 浏览器搜索作为兜底；结果写 `POST /api/effect/monitor`（indexed/not_indexed/pending），记录 engine/查询词/时间；
- 引用：AI 回答的引用链接已入 `citations_json`，现有 `coverage` 按 URL 匹配；新增按来源分类（见 §3）；
- 定时：baseline 在发布前；post 在发布后 24h / 72h / 7d；先手动触发，稳定后加 Windows 任务计划或服务端定时。

### 1.6 GEO 侧需要的代码改动

- `ai_analysis_runs`：`source` 允许 `sampler`；新增 `sample_meta_json`、`failure_reason`（或复用 metrics_json）；迁移加列；
- 新增 `GET/POST /api/products/{pid}/ai-sampling/jobs`、`GET /api/ai-sampling/jobs/{id}`（或先由 worker 直接调 `runs` API，不建任务表）；
- 前端 `#/ai-analysis` 增加「自动采样」：选商品/问题/引擎/N/phase → 显示任务矩阵、进度、失败率；`#/effect` 采样充分性卡片显示每引擎 n、失败样本、按样本序号的方差/CI；
- 统计：比率用 Wilson 95% CI；前后配对用按问题聚类的 bootstrap 或置换检验；n<3 时继续只显示「参考」；
- 验收：3 个问题 × 3 引擎 × 3 次 = 27 条回答，成功采集 ≥95%，每条含全文+引用+截图；`#/effect` 的 `repeats_ok=true`，每引擎 n=3；人工抽查 5 条逐字一致。

---

## 2. 真实问题来源采集

### 2.1 现状问题

当前问题库由 LLM 从商品知识库反向生成（30~50 条，5~10 重点），不是真实用户提问分布；导致采样问题与内容选题可能与真实需求脱节。

### 2.1.1 意图词五维（2027-01-02 补充，依据 BV1vdb36vEGT p8）

> 参考视频《【生成引擎优化GEO】从零基础到实战…》p08「从SEO到GEO，从长尾词到意图词」：SEO 长尾词是**词组匹配**（标题塞关键词），GEO 意图词是**语义理解**（覆盖用户没说出口的地点/条件/预算/功能/情绪/目标）。详见 `docs/geo-intent-keywords-guide.md`。

问题采集/生成必须同时做**五维意图分类**（不能只抽关键词）：

| intent_dimension | 内容形态 content_form | 视频提到的发布平台 |
|---|---|---|
| task 任务 | 保姆级实操手册/分步教程 | 官网、百度百家、百度经验、知乎、小红书 |
| scene 场景 | 场景化叙事/故事/指南 | 小红书、公众号、携程、马蜂窝（旅游类） |
| comparison 比较与决策 | 对比文/评测（A vs B） | 什么值得买、B站、行业垂直媒体 |
| emotion 情感与求助 | 情绪安抚 + 应急预案 | 公众号、小红书、豆瓣小组、微博、百度贴吧 |
| result 结果与定义 | 成功案例/逆袭/新品发布/排行榜 | 新闻媒体、雪球（财经商业）、领英（职业）、知识星球 |

- 每条问题必须带 `intent_dimension`；`intent_elements_json` 记录地点/条件/预算/功能/情绪/目标；`content_form`、`channel_suggestion` 由五维推导；
- 五维各至少 10 条、合计约 100 条（与第一支视频「问题矩阵+FAQ 100 条」一致）；真实下拉/客服/电商导入为主，LLM fan-out 只作辅助；
- 内容生成按 `intent_dimension` 选模板：任务→步骤教程；场景→故事+场景要素；比较→对比表；情感→共情+应急方案；结果→真实案例/榜单/新品；
- 合规：情感维度不能只有标题党/恐吓，必须有可执行方案；结果维度必须真实证据/排名依据；比较维度只用可核验数据（事实核验）；
- 指标：问题覆盖、AI 提及/引用/推荐按 `intent_dimension` 拆分。

### 2.2 数据模型

- 新增 `query_signals` 表：`id, product_id, source(baidu_suggest/bing_suggest/360_suggest/sogou_suggest/platform_search/customer_service/import/ai_fanout), seed, query, rank, freq, intent, intent_dimension(task/scene/comparison/emotion/result), intent_elements_json, funnel_stage, meta_json, fetched_at`；
- `user_questions` 扩展：`source` 允许上述值 + 原 `llm/rule/manual`；新增 `parent_question_id`（fan-out 子问题）、`intent_dimension`（task/scene/comparison/emotion/result）、`intent_elements_json`、`content_form`、`channel_suggestion`、`funnel_stage`（discovery/comparison/use_case/brand/alternative/transaction）、`signals_json`（来源/排名/频次）、`source_ref`；
- 迁移：幂等加列（`migrate.py`）。

### 2.3 采集器（`app/agent/query_collector.py`）

| 来源 | 方式 | 说明 |
|---|---|---|
| 百度下拉 | `https://www.baidu.com/sugrec?pre=1&p=3&ie=utf-8&json=1&prod=pc&wd=<seed>` | 国内最优先；接口需实测确认，失败用 HTML 兜底 |
| Bing 中国下拉 | `https://api.bing.com/osjson.aspx?query=<seed>&market=zh-CN` | 国内可用补充 |
| 360 / 搜狗下拉 | `https://sug.so.360.cn/suggest?word=<seed>&encodein=utf-8&encodeout=utf-8&format=json` / 搜狗 ajax | 补充长尾 |
| 平台搜索下拉 | 知乎/什么值得买/头条/小红书/抖音/京东/淘宝 搜索页（agent-browser 或公开接口） | 有反爬/登录；用持久 profile 或改为 CSV 导入；只取公开下拉与前几条 |
| 客服/电商问大家 | 粘贴/CSV 上传（问题文本） | 真实需求金矿；只导入公开/授权数据 |
| AI fan-out | 用 qwen-plus（现有 LLM）把目标问题拆成子查询；或问 AI「用户还会问什么」 | 标注 `ai_fanout`（辅助，不替代真实搜索）；父子关系入 `parent_question_id` |

**种子词生成**：从商品推出 `品牌+型号`、`品牌+型号+怎么样/价格/测评/缺点/对比/静音/省电`、`品类+场景（宿舍/卧室/老人/学生）`、竞品名+对比；从基线 AI 回答的 `recommendations` 取竞品名。

### 2.4 清洗、聚类、优先级

- 归一化去重（标点/空格/同义）；合并跨来源同问；
- 意图映射到现有 7 类（价格/静音/节能/场景/对比/选购/功能）+ 五维 `intent_dimension`（任务/场景/比较与决策/情感与求助/结果与定义）+ `intent_elements_json` + `content_form`；保留 funnel_stage；
- 打分（可解释）：`score = 来源权重×排名/频次 + 业务价值 + 当前 AI 缺口（基线未提及/竞品主导/负面） - 内容成本`；
- 重点问题选 5~10 个（用于采样）；内容选题选 10~20 个；
- 覆盖回执：每个问题关联目标文章/已发布 URL/是否被引用；输出 `question_coverage`（无内容的问题清单）。

### 2.5 接口与前端

- `POST /api/products/{pid}/questions/collect`（后台任务：sources + seeds + max_per_seed）→ 写 `query_signals` + 候选问题；
- `GET /api/products/{pid}/questions/candidates?status=&source=`；
- `POST /api/products/{pid}/questions/import`（文本/CSV：question[,intent][,source]）；
- `POST /api/products/{pid}/questions/{qid}/fanout`（LLM 子问题）；
- `#/questions` 新增「真实问题采集」面板：商品、来源勾选、种子词、每词上限、采集 → 候选表（问题/来源/排名/意图/阶段/是否已在库/内容覆盖）；勾选加入 → 设重点；
- 展示「问题来源分布」「重点问题 n」「未被已发布内容覆盖的问题数」。

### 2.6 合规

- 只取公开下拉/公开页面；遵守 robots 与平台条款；不抓登录后私有内容；
- 不绕过验证码；遇验证码暂停等人工（复用 paocong 经验）；限速；
- 客服/电商数据须有授权；不把用户个人信息入库。

### 2.7 验收

- 输入种子 `美的 AB12` → 百度/Bing/360 各返回下拉，去重入库 ≥20 条；
- 上传 20 条客服问题 → 全部入库、意图分类正确率可抽检；
- 在 `#/questions` 看到来源标签与内容覆盖状态；选 5~10 个重点 → 自动成为采样矩阵的问题集。

---

## 3. 信源结构：官方自有 + 第三方权威

### 3.1 为什么这是 GEO 的硬缺口

AI 引擎更倾向引用官方/权威第三方/可检索的页面。当前内容主要在知乎/头条/值得买自发；缺官网官方页、检测报告、媒体评测、百科/问答。只增加自发稿，AI 仍可能不把你当“可信实体”。

### 3.2 数据模型

新增 `geo_sources`（信源库）：

`id, product_id, source_type(owned/third_party/ugc), source_kind(official_site/official_store/spec_page/review/media/encyclopedia/qa/ecommerce/ugc_platform), platform, domain, name, url, status(planned/contacted/published/indexed/cited), role_note, target_question_ids_json, article_id, publication_id, owner, notes, published_at, last_checked_at, created_at, updated_at`

第三方获取任务可复用 `data_gap_tasks` 新增 `task_type=source_acquisition`（或建 `source_tasks`）：目标站点/类型/为什么缺/需提供什么材料/联系人/截止时间/状态。

### 3.3 官方自有页（owned）

1. **找/建官方页**：从商品证据 `source_url`/`商品链接`/`说明书`/`检测报告` 找官方商品页/旗舰店页；没有 → 生成任务「先建官网商品页」；
2. **站点审计**：`POST /api/geo/site-audit` 跑分，目标 ≥85；
3. **生成修复包**（新增接口 `POST /api/products/{pid}/official-page-fixpack`，只基于已核验事实）：
   - `robots.txt` 片段（放行 GPTBot/OAI-SearchBot/ChatGPT-User/PerplexityBot/Google-Extended/Bytespider/CCBot/ClaudeBot/Baiduspider/Applebot-Extended；国内再加 Sogou/360Spider/YisouSpider）；
   - `/llms.txt`（品牌/型号/参数页/FAQ 链接 + 一句话说明）；
   - JSON-LD：`Product`（brand/model/offers/additionalProperty）、`FAQPage`、`Organization`、`BreadcrumbList`；
   - 页面大纲/文案：首段直答、参数表（值+单位+测试条件+来源）、适用/不适用、FAQ、更新时间、作者/机构；
   - `sitemap.xml`/canonical/noindex 检查清单；
4. 人工部署到官网/旗舰店 → 重新审计 → 在信源库登记 `owned` → 后续内容优先引用官方页；
5. 若只有电商旗舰店：官方参数页/说明书/检测报告同样按 owned 处理；不可修改的电商页至少保证信息一致。

### 3.4 第三方权威源（third_party）

1. **引用缺口分析**：从 baseline AI 回答 `citations_json` 按域名分类（官方/竞品/媒体/社交/电商/百科），对比竞品被引域名 → 输出「缺哪些类型/哪些站点」；
2. **候选发现**（crawler）：用 DeepSeek Search API 或百度/Bing/360 搜 `品牌+型号+评测/测评/拆解/对比/实测/缺点/值得买吗`、`品类+推荐/排行榜`，抓结果 URL/标题/排名/域名，写 `geo_sources(status=planned)`；
3. **优先级**：官方页 > 权威媒体/评测/检测报告 > 百科/知乎问答 > 电商旗舰店/商品页 > UGC 平台（头条/值得买/公众号/B站）；按相关性、权威度、是否已被 AI 引用、可触达性评分；
4. **触达任务**：生成资料包（真实参数表+测试条件+官方链接+可提供的样品/检测报告）+ 沟通话术；人工联系；状态跟踪 planned→contacted→published→indexed→cited；
5. **不做**：刷评/虚构用户评价/买假评测/伪造检测报告；付费合作按平台规则标注；
6. **监控**：对已发布第三方 URL 做收录核验 + AI 引用监测（是否出现在 answers/citations）；把来源类型写入 coverage。

### 3.5 指标与前端

- `coverage` 新增 `by_source_type`：owned/third_party/ugc 的发布数、收录数、被引用数、引用率；
- 引用份额：`official_citation_rate`、`third_party_citation_rate`、`our_content_citation_rate`、各域名类别份额；
- 新增 `#/sources`（或 `#/effect` 内「信源结构」卡片）：信源列表、类型筛选、状态、目标问题、引用次数、最后核验时间；
- 操作：新增信源、从基线引用一键生成缺口、生成官方页修复包、标记联系/发布/收录/被引。

### 3.6 验收

- 对一个真实商品输出：官网审计分 + 修复包（robots/llms.txt/JSON-LD/文案）+ 第三方缺口 Top10 + 每个缺口对应任务/资料包；
- 发布后 `#/sources` 能看到 owned/third_party/ugc 三类来源的状态与引用；
- `coverage` 可按来源类型拆开，能回答「AI 引用的是媒体还是我自己的稿」。

---

## 4. 指标升级（P1，测量成立后做）

- 比率：Wilson 95% CI；n<3 标注「样本不足」；
- 前后对比：按问题配对的 bootstrap/置换检验，输出 p 值或置信区间，不只报百分点；
- SOV：目标品牌提及数 ÷ 全部品牌提及数（按回答）；
- 平均推荐位次 / 首位率；情感四档（正/中/负/未提及）；
- 引用份额：我方域名/来源类型 ÷ 所有引用；引用域名类别分布；
- AI 流量归因：GA4 渠道正则（chatgpt.com/perplexity.ai/doubao.com/kimi/元宝等）+ 服务器日志 AI 爬虫计数 + UTM；
- 失败样本单列，不进分母。

## 5. 落地顺序与边界

1. **采样 worker（参考 paocong）**：先做国内 3~5 引擎 + 回答/引用/截图采集 + 收录核验；验收：3×3×3=27 条、≥95% 成功；
2. **真实问题来源**：百度/Bing/360 下拉 + CSV 导入 + fan-out；验收：候选 ≥20 条并接入采样问题集；
3. **信源结构**：信源库 + 官方页修复包 + 引用缺口/第三方任务；验收：修复包 + Top10 缺口任务；
4. **指标升级/流量归因**：在测量成立后做。

不能自动化/仍需人工：登录与验证码、平台条款授权、第三方媒体联系与发稿、真实送测/检测、官网部署。系统负责「采集 → 分析 → 生成任务/修复包 → 监控 → 复测」，不绕过平台风控、不编造。
