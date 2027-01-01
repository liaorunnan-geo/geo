# GEO 项目（生成式引擎优化 / Generative Engine Optimization）

> 目标：研究并实践 **GEO**——让品牌/内容在 AI 生成式搜索引擎（豆包、DeepSeek、腾讯元宝、文小言、Kimi、ChatGPT 等）的答案中获得更高可见度和更准确的呈现。
> 本文件夹是项目的唯一档案库：所有调研、实验、决策与结果都沉淀在这里。

## 目录结构

```
geo/
├── AGENTS.md            ← ⭐ 智能体工作规则：任何 AI 协作者必须先读并遵守
├── README.md            ← 你在这里：项目总览与使用说明
├── PITFALLS.md          ← 坑与经验总结
├── RESOURCES.md         ← 资料与常用链接
├── .env.example         ← 环境变量占位（不含真实值，真实凭据在统一机密仓库）
├── docs/                ← 调研、策略、实验设计文档
└── records/
    ├── TEMPLATE.md      ← 工作记录模板
    └── 日期-主题.md     ← 每次工作一页：目标、动作、结果、下一步
```

## 工作流约定

1. **每次工作前** → 复制 `records/TEMPLATE.md`，重命名为 `日期-主题.md`，先填目标
2. **工作中/后** → 记录动作、结果、数据证据（AI 答案截图/文本、排名变化）
3. **踩坑时** → 当场记入 `PITFALLS.md`（现象 → 原因 → 解决 → 预防）
4. **复盘时** → 在记录末尾写"下一步决策"
5. **AI 协作者** → 任何智能体参与前，必须先读 `AGENTS.md`

## 机密与统一机密仓库（2026-12-23 起）

- 统一机密仓库（所有项目共用）：`liaorunnan/medical-secrets` → 本项目子目录 **`geo/`**（`server.json`、`db.json`、`geo.env`、`deploy_key`、`deploy_key.pub`、`reference/`）
- 本业务仓库**不含任何真实凭据**：`.env`、`.secrets/` 已加入 `.gitignore`，相关 Git 历史已清理；仓库内只保留不含真实值的 `.env.example`
- 服务器生产环境变量 `/home/ubuntu/geo/.env`（权限 600，由服务器持有，CI rsync 不覆盖）；CI/CD 凭据使用 GitHub Actions Secrets（`GEO_SERVER_HOST` / `GEO_SERVER_USER` / `GEO_SERVER_SSH_KEY`）
- **禁止回传**：严禁把统一机密仓库中的文件或真实值写回本仓库（代码/文档/日志/分支/tag/issue）；详见 `AGENTS.md` 规则5 与 `docs/server.md`

## 当前状态

- [ ] 优化目标确认（优化哪个品牌/产品/网站？目标 AI 平台？）
- [ ] 现状摸底（目标关键词在各 AI 引擎的当前呈现）
- [ ] GEO 策略文档
- [ ] 第一轮实验与效果追踪

## 基础设施

- [x] 腾讯云服务器接入（119.29.166.205，详见 `docs/server.md`）
- [x] 对外服务上线：http://119.29.166.205:16688 （docker compose 部署，FastAPI）
- [x] CI/CD：push 到 main 自动同步服务器并重建服务（`.github/workflows/deploy.yml`）
- [x] 数据库三件套：PostgreSQL 16 / Neo4j 5.26 / Milvus 2.5.4（均 127.0.0.1，SSH 隧道访问）

## 系统模块

- [x] **模块一：商品信息采集与商品知识库** → http://119.29.166.205:16688 （前后端 + 采集 Agent + PG 入库 + 人工核验；设计见 `docs/module1-product-kb.md`）
- [x] **模块二：用户问题挖掘** → 同一服务（http://119.29.166.205:16688 `#/questions`）：基于商品知识库调 LLM（qwen-plus）挖掘消费者会问 AI 的问题，7 类意图、30~50 个候选、5~10 个重点问题；设计见 `docs/module2-question-mining.md`
- [x] **模块三：AI 推荐分析（现状摸底基线）** → 同一服务 `#/ai-analysis`：豆包 / DeepSeek / Kimi 联网实测 → 记录 AI 推荐品牌型号、推荐原因、引用网站文章、证据参数、我方缺失公开信息；首轮基线报告见 `docs/module3-ai-baseline.md`
- [x] **模块四：内容生产 Agent（人群 → 平台 → 文章）** → 同一服务 `#/content`：按 6 类人群画像匹配 7 个平台（小红书 / 知乎 / 今日头条 / 抖音 / 什么值得买 / B站 / 公众号），基于知识库 + 用户问题生成平台风格文章，并做事实核对（编造参数 / 虚构体验 / 内部术语 / 未提供链接）；设计见 `docs/module4-content-agent.md`
- [x] **模块四·升级：多 Agent 编排 + 技能库 + 人工审核（v0.4.0）** → 同一服务 `#/content`：主 Agent 编排 7 个子 Agent（人群洞察 / 平台策略 / 问题策划 / 内容写作 / 事实核对 / 合规审核 / 人工审核调度），每个子 Agent 自动检索技能库（23 个技能）选技能；生成即进入「待人工审核」，审核员通过/驳回/重新提交，改稿自动重审，全程 `content_reviews` 留痕；设计见 `docs/module5-multi-agent-review.md`
- [x] **v0.7 重构（2026-12-26）**：采集准确性（否定语义/售价-电费-优惠区分/总档位 vs 测试档位/多测试条件/原始单位与证据）、知识库（参数版本/核验重置/基础信息双向同步/证据追溯/冲突检测/仅用已核验事实生成）、结构化事实核验（型号+参数名+值+单位+条件+证据，阻断不可核验事实发布）、文章版本与发布快照绑定/幂等/并发控制、AI 分项指标（品牌/型号提及、正向/负面/首位、官方引用、参数准确率）、内容策略与资料补充任务、平台推荐信号算法、**模块七 GEO 效果监测**（`#/effect`，同问题集发布前后对比/收录监测/趋势）；设计见 `docs/requirements-v0.7-refactor.md`、`docs/module7-effect-monitor.md`、`docs/migration-v0.7.md`
- [x] **v0.7.2 批量内容生成（2026-12-28）**：`POST /api/products/{id}/content/generate-batch` 按「人群 × 平台」矩阵一次排队生成多篇（默认 3 人群 × 3 平台 = 9 篇，上限 12；问题按组合轮流分配；停用平台不可选；每篇独立 Agent 链路 + 事实核验 → 待人工审核）；前端内容页新增批量生成卡片
- [x] **v0.7.3 GEO 符合性修复（2027-01-02）**：**批量审核**（`POST /api/content/articles/review-batch`，逐篇事实核验/版本绑定/失败明细）+ **批量发布与发布队列**（`POST /api/publish/tasks/batch`；`GET /api/publish/queue`、`POST /api/publish/queue/next`，FIFO + 同平台串行 + 冷却 + 原子领取）；**测量修复**（AI 采样 `sample_index`/`source`/`search_enabled`，每引擎每问题每阶段 ≥3 次重复采样提示，`coverage` 有效覆盖：已发布 URL → 收录 → 被 AI 引用）；**E-E-A-T 红线**（无已核验实测数据/真实用户评价时「实测/亲测/证言」由提醒改为阻断）；**标题差异化闸门**（与已通过文章标题 Jaccard≥0.75 阻断）；**模块八 站点 GEO 就绪度审计**（`POST /api/geo/site-audit`：robots 放行 AI 爬虫、llms.txt、sitemap、JSON-LD、可提取正文、答案结构，效果页可一键审计官网/参数页）；回归 **70 passed**。详见 `docs/module4-content-agent.md` §13、`docs/module6-browser-publisher.md` §12、`docs/module7-effect-monitor.md` §6、`docs/module8-site-audit.md`
- [x] **模块八：站点 GEO 就绪度审计（v0.7.3）** → 同一服务 `#/effect` 底部：输入官网/官方参数页 URL → 只读检查 HTTPS/状态、robots.txt 对 10 个主流 AI 爬虫放行、llms.txt、sitemap.xml、JSON-LD（Product/FAQPage/Article/Organization 等）、title/meta/H1/canonical、noindex、可提取正文量、答案结构（H2/H3/列表/表格/FAQ）、作者/时间信号；输出 0~100 分与逐项整改建议；设计见 `docs/module8-site-audit.md`
- [x] **GEO 效果口径与上传商品操作手册（2027-01-02）**：GEO 看四层（可见度/引用/准确性/业务）；含测量纪律（固定问题集 × 3 引擎 × N≥3 × 24~72h）、上传商品后的 0~8 步、诊断表、两周节奏模板与现存缺陷清单，见 `docs/geo-operation-playbook.md`
- [ ] **v0.8 设计草案（2027-01-02）**：国内 AI 采样 worker（参考 paocong 的 agent-browser 封装 + DeepSeek Search/Fetch 收录核验）、真实问题来源采集（百度/Bing/360 下拉 + 导入 + fan-out）、信源结构（geo_sources + 官方页修复包 + 第三方缺口任务）、指标升级；见 `docs/geo-v0.8-measurement-sources-queries-design.md`
- [x] **对照豆包 GEO 视频的差距分析（2027-01-02）**：按《豆包GEO怎么做？保姆级教程公开》的逻辑（豆包优先、四步流程、三层信源、引用层五要素、落地四步、人群+场景+意图）对 v0.7.3 做 20 项功能对比与 P0/P1/P2 缺陷清单；见 `docs/geo-vs-doubao-video-gap-analysis.md`
- [x] **豆包 GEO 五阶段指导文档（2027-01-02）**：按引用层五要素（语义匹配/摘取结构/一致性·交叉验证/时效性/高数据）整理视频音频转写与操作模板、清单、案例；含豆包优先、三层信源权重（字节生态/二次信源）、错误打法、落地四步、问题矩阵 FAQ、人群+场景+意图、搜同行；见 `docs/doubao-geo-five-stages-guide.md` 与 `records/evidence/20270102-doubao-geo-video/`
- [x] **GEO 关键词/意图词五维指导（2027-01-02）**：依据 BV1vdb36vEGT p08（从SEO到GEO，从长尾词到意图词）整理：长尾词=词组匹配→意图词=语义理解；五维意图词（任务/场景/比较与决策/情感与求助/结果与定义）的内容形态、发布平台、模板与检查清单；更新 v0.8 问题采集设计；见 `docs/geo-intent-keywords-guide.md` 与 `records/evidence/20270102-geo-intent-video/`
- [x] **v0.8.0 五维意图词字段 + 抽样 worker + 信源库（2027-01-02）**：问题库新增 `intent_dimension / intent_elements_json / content_form / channel_suggestion / funnel_stage`（迁移回填旧问题）；问题挖掘 Prompt/规则模板按五维生成、重点问题尽量覆盖五维、只基于已核验参数；新增 `app/agent/ai_sampler.py`（参考 paocong 的 agent-browser 封装；豆包优先，支持 DeepSeek/Kimi/元宝/文小言；矩阵×N≥3、source=sampler、截图、登录/超时/选择器失败不编造）；新增 `geo_sources` 信源库 + 官方页修复包 + 从 AI 引用发现候选 + `#/sources` 页面；82 passed。见 `docs/module9-ai-sampler.md`、`docs/module10-source-registry.md`
- [x] **v0.9.0 GEO 深化（2027-01-02）**：① 五维内容模板接入内容写作（Prompt v2.3-20270102 + 规则兜底五维标题/段落）；平台策略按意图维度渠道建议推荐（task→知乎、scene/emotion→公众号、comparison→值得买、result→头条）；文章 meta 记录 intent_dimension/content_form/channel_suggestion；② 效果页：Wilson 95% 置信区间、竞争声量 SOV、按五维意图词拆分（问题数/基线n/发布后n/提及/正向/引用）、AI 流量/转化归因（新表 ai_traffic_records + `/api/ai-traffic` + 录入/删除）；③ 信源结构接入 `geo_strategy`（source_structure + 渠道维度）与 `coverage.by_source_type`；④ 采样器探针：DeepSeek 跳 sign_in、Kimi/豆包需登录（LoginRequired 已识别），真实登录态验收仍待人工；88 passed。
- [x] **Agent 逻辑链梳理（2027-01-02）**：按代码实际行为梳理「采集 Agent / 问题挖掘 / AI 分析 / 内容生产主 Agent（7 子 Agent）/ 审核 / 发布主 Agent（4 子 Agent）/ 效果监测 / 站点审计」的输入、中间步骤、输出，明确主 Agent 是固定编排器、子 Agent 技能检索是关键词匹配、LLM 只在 4 个点调用；见 `docs/geo-agent-chain.md`
- [x] **v0.7.1 文章生成提示词 v2（2026-12-27）**：借鉴开源 GEO 项目（Ansvisor / GeoLook / E-GEO / GEOFlow）引入「答案前置 / 可抽取块（定义句·带单位数字·对比表·编号步骤·FAQ）/ 自包含句 / 适用边界 / 反堆砌 / 反模板腔」，保留原 9 条事实红线，`WRITE_PROMPT_VERSION=v2.2-20261227` 写入文章 meta；详见 `docs/module4-content-agent.md` §11、`tests/test_prompt_v2.py`
- [x] **模块六：发布中心 + 浏览器发布子Agent（v0.6.0）** → 同一服务 `#/publish`：仅审核通过文章可发布；发布主 Agent 编排 5 个子 Agent（发布前检查/发布包组装/**封面制作 cover_designer**/浏览器发布子Agent 选平台技能+11步计划/发布结果回填），`content_publications` 记录任务；浏览器发布子Agent 技能 `geo-browser-publisher`（WorkBuddy 浏览器技能 + **Windows 原生文件上传 `tools/browser_upload_helper.py`**：封面/配图经系统文件对话框上传，草稿 `draft_saved` 可续发）；**小红书渠道已停用发布**。实测结果：知乎、今日头条已发布成功，**什么值得买已发布**（补封面+正文配图+话题后：https://post.smzdm.com/p/az8zg3e0/ ）；设计见 `docs/module6-browser-publisher.md`

## 兄弟项目

- `ad-traffic`：广告投放项目（付费流量）
- `medical`：医疗项目
- `llm-*`：大模型训练系列项目

---
*创建于 2026-12-21*
