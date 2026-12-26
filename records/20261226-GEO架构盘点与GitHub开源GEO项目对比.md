# 记录-20261226-GEO 架构盘点与 GitHub 开源 GEO 项目对比

## 基本信息

- 日期：2026-12-26
- 目标：盘点当前 GEO 系统（v0.7）的真实架构，调研 GitHub 上代表性开源 GEO 项目，找出差距与可落地的改进点（只做调研与记录，不改代码）
- 执行人/智能体：WorkBuddy（探索+联网调研）
- 关联：[[20261226-GEO项目v0.7重构与效果监测]]

## 动作与过程

- 代码盘点：读取 `app/main.py`（路由/辅助函数）、`app/models.py`、`app/agent/*.py`、`app/static/app.js`、`docker-compose.yml`、`.github/workflows/deploy.yml`、`README.md`、`docs/requirements-v0.7-refactor.md`
- 统计：`app/main.py` 2016 行 / 61 个路由；`app/models.py` 298 行 / 13 张表；`app/agent/` 18 个模块约 5,700 行；`app/static/app.js` 2060 行；`tests/` 8 个文件
- GitHub 调研（2026-12-26 经 WebSearch / WebFetch 读取 README）：elmohq/elmo、aigclink/geolook、ansvisor/ansvisor、limelit-co/open、yaojingang/GEOFlow、wgtfee/niubigeo、Auriti-Labs/geo-optimizer-skill、mverab/eGEOagents、tentenco/awesome-geo（资料索引）
- 另核对：代码中未出现 `neo4j` / `milvus` / `pymilvus` 引用；`main.py` 无 auth/login/token 逻辑；后台任务走 FastAPI `BackgroundTasks`（进程内）

## 当前架构（v0.7 实测）

**形态**：单体 FastAPI（`geo-web`，8000→16688）+ 单页原生 JS SPA（7 页面：商品知识库 `#/products`、问题挖掘 `#/questions`、AI 推荐分析 `#/ai-analysis`、内容生产 `#/content`、发布中心 `#/publish`、效果监测 `#/effect`、任务 `#/jobs`）+ PostgreSQL 16（13 张表）+ LLM（OpenAI 兼容，可降级规则）。

**部署**：Docker Compose + GitHub Actions（push main → rsync → `docker compose up -d --build`）。compose 内还声明了 Neo4j 5.26 / etcd / MinIO / Milvus 2.5.4（绑定 127.0.0.1，内存限额合计很重），**当前应用代码未使用**。

**数据模型（13 表）**：products、product_params、product_param_versions、product_evidence、collection_jobs、audit_logs、user_questions、ai_analysis_runs、content_articles、content_reviews、content_publications、data_gap_tasks、index_monitor_records。

**Agent 层（18 模块）**：
- 采集：fetcher / parsers / pipeline / extractor / normalizer / factlib（规则+LLM 双抽取、冲突双留、证据/原始单位/测试条件）
- 问题挖掘：question_miner（7 类意图，30~50 候选，5~10 重点）
- AI 推荐分析：ai_analyzer（7 项指标 + 参数准确率；引用只认录入清单）+ geo_strategy（平台信号 / 策略 / 缺口任务 / 引用链接匹配）
- 内容生产：orchestrator + subagents（7 子 Agent）+ skills（23 技能）+ content_writer（`validate_article` 结构化事实核验、合规扫描、仅用已核验事实）+ llm
- 发布：publish_orchestrator（预检/发布包/封面/11 步浏览器计划/版本+快照绑定+状态机）+ cover_maker + snapshots
- 效果：effect_monitor（8 项指标、同问题集前后对比、公式与有效样本量）

**闭环**：采集 → 知识库核验 → 问题挖掘 → AI 基线（**目前人工在浏览器提问后把回答粘贴录入**）→ 竞品/引用/缺口 → 策略 → 生成 → 事实核验 → 人工审核 → 发布任务 → **浏览器发布子 Agent（Chrome + Windows 原生文件上传 helper）** → 收录监测（**手工录入**）→ 发布后复测（**人工再采样**）→ `#/effect` 前后对比 → 下一轮。

**现状要点（也是短板）**：
1. AI 采样全靠人工：浏览器里问豆包/DeepSeek/Kimi 后复制回答 → `POST /api/ai-analysis/runs`，无自动化、单次样本、无重复采样/置信区间、无 surface（网页/API）/联网开关/地区/语言等条件字段。
2. 无站点/实体技术就绪度审计（robots.txt / llms.txt / JSON-LD / 无 JS 可读 / 段落可引用性 / AI 爬虫拦截 / 爬虫日志）。
3. 后台任务为 `BackgroundTasks` 进程内线程，无持久队列/重试/心跳/定时调度；重启丢任务、无法横向扩展。
4. 公网 16688 直接暴露，**无登录/鉴权/API Token**，无操作审计（audit_logs 只有基础表）。
5. Neo4j + Milvus + etcd + MinIO 部署但未接入代码（约占大量内存）。
6. 收录监测、发布后复测都靠手工；没有定时复测/自动 verify。
7. 指标体系已有 8 项（品牌提及/型号提及/正向/负面/首位/官方引用/我方内容引用/参数准确率），但缺 Share of Voice、平均位次（position）、四档情感、引用域名分类与份额、query fan-out。

## GitHub 开源 GEO 项目调研（2026-12-26）

| 项目 | 规模 | 形态/技术栈 | 核心能力（与我们的关系） |
|---|---|---|---|
| [elmohq/elmo](https://github.com/elmohq/elmo) | ≈960★ MIT | TS 单体 + Postgres + pg-boss 队列 | 持续采样平台：每 prompt 每天多轮跑各引擎（真实 App 抓取 + 模型 API）；Judge 判提及/情感/位置并保留原文段落；SOV 竞品榜；引用按域名+类别分组；Query fan-out；55 国家/语言；MCP + SDK；机会清单 |
| [aigclink/geolook](https://github.com/aigclink/geolook) | 861★ MIT | Python 单机（stdlib http.server，无 DB，JSON/MD 文件） | 端到端实施：17 引擎（10 API + 7 手工）；逐问题诊断类型（疑似负面/竞品垄断/缺席/低排位）；百度/Google suggest 拓词 + 快照 diff；四层站点审计（Access→Orientation→Understanding→Quotability，RFC9309 robots、CDN/WAF 用真实 AI UA 差分探测、llms.txt、段落级可引用）；19 渠道地图；工单（风险分级+验收+自动 verify 回归重开）；内容工作台（可引用性预检+防编造 lint+分发清单）；llms.txt/JSON-LD/归因包；支持 WordPress/公众号草稿/GitHub/webhook/X/Reddit |
| [ansvisor/ansvisor](https://github.com/ansvisor/ansvisor) | ≈286★ MIT | Next.js 16 + Express + Supabase | 13 平台真实界面抓取；12 指标；50+ 站点审计检查；30 个内置 Agent（human-in-the-loop）；内容计划/生成；MCP；指标可下钻到回答 |
| [Auriti-Labs/geo-optimizer-skill](https://github.com/Auriti-Labs/geo-optimizer-skill) | ≈1.5k★ MIT | Python CLI + MCP + GitHub Action | 站点 GEO 就绪度审计：9 大类 100 分 + 47 项 Citability 检查；27 个 AI 爬虫；提示词注入检测、Trust Stack、RAG chunk readiness、Content Decay、Multimodal/WebMCP；`geo citations` 默认 8 次采样 + 置信区间；8 种输出（含 SARIF）；SSRF 防护 |
| [limelit-co/open](https://github.com/limelit-co/open) | 432★ Apache-2.0 | Go 单二进制 + SQLite | 口径极严：`api` 与 `scraped` 永不混算；branded prompt 剔除；未渲染答案剔出分母；每数字带 n（<20 提示）；提及用确定性文本搜索（非 LLM）+ matcher offset；7 引擎 11 provider；MCP-first（stdio/HTTP）；每日预算硬上限；全量导出 |
| [yaojingang/GEOFlow](https://github.com/yaojingang/GEOFlow) | ≈4.3k★ AGPL-3.0 | Laravel/PHP 平台 | 企业 GEO 运营：知识导入（TXT/MD/DOCX/PDF/PPTX + 向量检索）→ AI 生产 → 质量门禁（知识证据/数据/引文/广告法/发布语境；评分+原文定位+历史）→ 人审 → 多站点分发（官网/托管站/WP REST/API/Agent）；人工发布工作台（工单+Chrome 助手+回执）；llms.txt/Schema/OG/sitemap；AI 可见性+AI 爬虫分析；独立 Updater 备份回滚；API v1 + CLI + Agent Skill |
| [wgtfee/niubigeo](https://github.com/wgtfee/niubigeo) | ≈11k★ Apache-2.0 | Node.js + OpenRouter | 证据链优先：模型认知 vs 自然发现分开测；联网/不联网分开记；Provider Citation 与正文 URL 分开；失败/不确定保留不编造；多模型对照；关键词监测（Discovery/Alternative/Comparison/Brand/Use-case）+ 定时；重复采样 |
| [mverab/eGEOagents](https://github.com/mverab/eGEOagents) | 224★ MIT | Python CLI + Claude Code skills | 重写保真门禁（不增删数字/链接、不加原文没有的绝对化/紧迫词、表格代码块不变、词数≥80%）；从 tracker 导出修引用缺口；loop 状态账本；离线 eval 评测集 |
| [tentenco/awesome-geo](https://github.com/tentenco/awesome-geo) | 资料库 | 方法论索引 | 研究/官方指引：KDD 2024 GEO 论文、AutoGEO、C-SEO Bench、"Don't Measure Once"（重复采样）、Google 2026 生成式搜索指南 + GSC 生成式报告、Bing AI Performance |

## 对比结论

### 我们已经领先的地方（别丢）
1. **端到端闭环且内容侧最完整**：采集→核验→挖题→基线→策略→生成→事实核验→人审→发布→监测→对比，多数开源项目只做"监测/审计"；GEOFlow 有内容门禁但无我们这种「参数版本 + 商品快照 + 发布绑定 + 幂等并发」。
2. **商品知识库治理**：参数版本历史（`product_param_versions`）、修改重置核验、基础信息双向同步、数据冲突检测、原文证据/原始单位/测试条件多条件并存、LLM 与规则冲突双留 — 比调研项目都细。
3. **结构化事实核验 + 发布一致性**：`validate_article` 按 型号+参数名+值+单位+条件+证据 绑定 KB；改稿版本+1、旧审核失效、旧任务取消、发布任务绑定文章版本与商品快照哈希、幂等键、原子 claim/result；这类"内容真实性/版本一致性"是开源 GEO 工具普遍缺失的。
4. **中文平台真实发布**：知乎/今日头条/什么值得买浏览器发布子 Agent（含封面/配图/话题/草稿续发），开源项目里几乎没有同等深度（GeoLook 只做到 WP/公众号草稿）。
5. **工程纪律**：44 个 pytest 回归 + 迁移脚本 + CI/CD，在同类项目里算规范。

### 主要差距（对照来源）
| 差距 | 我们现在 | 开源做法 | 来源 |
|---|---|---|---|
| AI 采样自动化 | 人工复制粘贴，单次样本 | 定时多轮采样；真实 UI + API 双通道；重复采样+置信区间 | elmo / geolook / limelit / niubigeo / geo-optimizer-skill |
| 测量口径与统计 | 有 8 指标+有效样本 n | api/scraped 不混算；branded 提示词剔除；未渲染回答剔出分母；每数字带 n；失败/不确定单列 | limelit / niubigeo / elmo |
| 指标丰富度 | 提及/推荐/引用/参数准确率 | + SOV、平均位次 position、四档情感、引用域名/类别份额、query fan-out、竞品对比、机会清单 | elmo / geolook / ansvisor |
| 站点/实体技术审计 | **完全没有** | 9 大类 100 分、47 项 citability、27 爬虫、RFC9309 robots、CDN/WAF 真实 UA 差分、llms.txt、JSON-LD、段落可引用性、提示注入检测 | geo-optimizer-skill / geolook / ansvisor / GEOFlow |
| 调度与任务架构 | BackgroundTasks 进程内线程 | 持久队列 worker（pg-boss）、worker 心跳、定时调度、自动复测/回归重开 | elmo / GEOFlow / geolook |
| 证据可审计 | 存回答文本+解析 JSON | 原文 offset/段落定位、matcher 规则、parser/prompt 版本、采样条件元数据（surface/联网/地区/语言/账号/时间） | limelit / niubigeo / elmo |
| 收录/复测自动化 | 手工录入 | 自动 verify + 定时复测 + 快照 diff + 爬虫日志 | geolook / GEOFlow / GEOInflow |
| 安全与多租户 | 公网无鉴权 | API key/token、限权、预算上限 | limelit / elmo / ansvisor |
| 集成交付 | 只有 Web + REST | MCP server、CLI、SDK、Agent Skill | elmo / limelit / geo-optimizer-skill / geoflow |
| 需求挖掘 | LLM 基于 KB 生成 | 公开 suggest（百度/Google）+ 快照 diff 发现上升需求；问题分漏斗阶段 | geolook / ansvisor / limelit |
| 重写保真 | 事实核验（数字/单位/条件） | fidelity gate：禁新增链接/绝对化/紧迫词、保留表格代码块、词数下限 | eGEOagents |
| 资源卫生 | Neo4j/Milvus 等 4 容器闲置 | — | 本次代码核对 |

## 改进建议（按优先级）

**P0（先补齐"测得准、跑得稳、安全"）**
1. **AI 采样自动化 + 重复采样**：`ai_analysis_runs` 增 `sample_meta_json`（surface=web/api、search_on、region、language、engine_version、run_index、prompt_version、sampler）；同问题默认 N≥3 轮聚合（均值/区间/方差），失败样本 `status=failed` 不计入分母；保留人工录入入口但标注 source。优先 API 直连 DeepSeek/豆包(方舟)/Kimi/通义（联网开关），浏览器采集做兜底。参考 elmo/limelit/niubigeo/geo-optimizer-skill。
2. **指标口径升级**：每指标统一带 n；加 SOV、平均位次、四档情感、引用域名分类（官方/竞品/媒体/社交/电商/百科）与份额；提及判定确定性优先（品牌别名+型号整词+域名文本搜索，LLM 只做归因/缺口）；未成功渲染/解析的样本剔除分母并显式标注。参考 limelit 的 `api/scraped` 不混算、branded 剔除、n<20 提示。
3. **站点 GEO 就绪度审计（新模块 `#/audit`）**：robots.txt 对 AI 爬虫放行、llms.txt、JSON-LD（Product/FAQ/Article/Organization）、canonical/sitemap、无 JS 可读、段落可引用性、E-E-A-T、WAF/CDN 对真实 AI UA 拦截、AI 爬虫日志统计。按 geo-optimizer-skill 9 维评分做 v1，慢慢加 citability 细项。
4. **任务队列 + 调度**：把采集/生成/（未来）采样从 BackgroundTasks 迁到持久队列 + 独立 worker（心跳/重试/超时/幂等），加定时任务（每日采样、收录复查、每周复测）。参考 elmo pg-boss、GEOFlow worker。
5. **鉴权 + 最小暴露**：管理端登录/API Token、MCP token（无 token 拒绝一切）、操作审计；16688 前加反向代理或只开内网/白名单。参考 limelit token 规则。

**P1（把闭环做深）**
6. **收录监测与复测自动化**：定时复测同问题集 → 自动写 post run → `#/effect` 自动出对比；自动/半自动收录检测（索引查询 + 引用匹配），未收录超时提醒。参考 geolook auto-verify、GEOFlow updater。
7. **问题库升级**：百度/Google suggest 拓词 + 快照 diff（上升需求）；问题加漏斗阶段（discovery/comparison/use-case/brand/alternative）与诊断标签（absent / competitor-dominated / low-rank / suspected-negative）→ 自动生成工单。参考 geolook/ansvisor/limelit。
8. **策略增强**：把 query fan-out、引用域名份额、"竞品有而我没有的信源"纳入 `geo_strategy`；选题工单化（优先级/成本/风险/验收标准）。
9. **内容保真增强**：`validate_article` 增加 eGEOagents 式 fidelity gate（不新增链接/绝对化/紧迫词、词数下限、表格不丢）+ 引用来源段落定位；输出可发布的 JSON-LD/llms.txt 片段。
10. **证据链与可复现**：AI run 存原文 + 定位（quote/offset）；记录 parser_version/prompt_version/sample_meta；对比时版本不一致给 warning 或禁止直接比。参考 limelit/niubigeo。
11. **数据资源清理**：确认 Neo4j/Milvus 是否规划使用（知识图谱/向量检索）；不用就从 compose 移除，释放服务器内存（3.6G 机型）。

**P2（生态与长期）**
12. **MCP server + CLI**：把指标查询、问题、采样触发（经确认）、审计、策略、缺口任务做成 MCP 工具（参考 elmo/limelit/geo-optimizer-skill），让 Claude Code/Codex 直接读写工作流。
13. **多品牌/组织/多语言/多地区**：项目隔离与成员权限；地区/语言维度；对标 elmo 55 国、ansvisor 13 语。
14. **AI 流量归因**：GA4 "AI 引擎"渠道正则、服务器日志 AI 爬虫计数、UTM；打通"可见度→访问→转化"。参考 geolook 归因包、ansvisor AI traffic。
15. **方法论文档公开**：把 METRIC_DEFS 扩成 methodology 页，引用 KDD 2024 GEO、"Don't Measure Once"、Google/Bing 官方生成式搜索文档；所有指标可重算。

## 问题记录

- GitHub 按名字猜的三个仓库地址（niubigeo/geo-console/ai-content-forge 的某些组织路径）404 — 改用搜索结果里的真实仓库（wgtfee/niubigeo、yaojingang/GEOFlow）后取得 README；不记录错误地址。

## 复盘与下一步决策

- 本次结论：v0.7 在"商品知识库治理 + 内容事实核验/版本一致性 + 中文平台发布"上领先多数开源 GEO 项目；但在"AI 采样自动化与统计口径、站点技术审计、调度队列、鉴权、MCP 集成"上明显落后。
- 学到什么：开源生态（elmo/limelit/niubigeo/geolook/geo-optimizer-skill）共同趋势是「可复现的测量（多轮采样、分母规则、每数字带 n、证据定位）+ 审计/执行闭环 + 可被 Agent 调用（MCP/CLI）」；GEOFlow 与我们形态最接近（企业内容运营），可作为内容门禁/分发/工作台的参照。
- 下一步（待项目所有者拍板优先级）：建议先做 P0-1（采样自动化+重复采样）、P0-5（鉴权）、P0-3（站点审计只读版），再做任务队列与指标口径升级；代码改动按需求文档→迁移→测试→部署流程走。
