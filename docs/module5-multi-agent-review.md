# 模块五：多 Agent 编排 + 技能库 + 人工审核

> 在模块四「内容生产」基础上升级：**每一步由一个独立子 Agent 负责，主 Agent 只做编排**；
> 每个子 Agent 开工前都先在**技能库（23 个 skill）**中检索并选用最合适的技能（记录匹配度与命中依据）；
> **文章生成完成即进入「待人工审核」队列**，必须由人审核通过才可发布，审核/驳回/修改自动重审全程留痕。
> 入口：http://119.29.166.205:16688/#/content （v0.4.0）

## 1. 架构

```
                    ┌───────────────────────────────────────────────┐
                    │  GEO 内容生产主 Agent（content_orchestrator）   │
                    │  只做编排：按序调度、记录技能选择、汇总、提交审核  │
                    └───────────────────────┬───────────────────────┘
                                            │ 调度（7 步）
   ┌────────────────────────────────────────┼────────────────────────────────────────┐
   ▼                    ▼                   ▼                   ▼                    ▼
人群洞察子Agent    平台策略子Agent      问题策划子Agent      内容写作子Agent      事实核对子Agent
   │                    │                   │                   │                    │
   │ 检索技能库            │ 检索技能库           │ 检索技能库（可重选）   │ 检索技能库            │ 检索技能库
   ▼                    ▼                   ▼                   ▼                    ▼
预设人群画像解析      人群平台顺位自动匹配   重点问题优先策略      7个平台风格技能       全量事实核对
自定义人群语义归类    指定平台适配校验       自选问题子集策略      + 规则兜底写作
                                          无重点按热度补齐
   │                    │                   │                   │                    │
   └────────────────────┴───────────────────┴───────────────────┴────────────────────┘
                                            │
                    ┌───────────────────────┴───────────────────────┐
                    ▼                                               ▼
             合规审核子Agent  ──检索技能库──▶ 合规与 GEO 覆盖全检      人工审核调度子Agent ──▶ 人工审核队列提交
             （广告法极限词/平台敏感词/GEO 覆盖）                     （生成审核单，进入待人工审核）
                                                                             │
                                                                             ▼
                                                         人工审核（审核员：通过 / 驳回）
                                                         pending_review → approved / rejected
                                                         rejected → 修改后 resubmit → pending_review
                                                         approved 后修改内容 → 自动回到 pending_review
```

- **主 Agent**：`app/agent/orchestrator.py`（`ORCHESTRATOR = GEO 内容生产主 Agent v1.0`），只负责编排、日志、落库与提交人工审核，不直接做业务步骤。
- **子 Agent**：`app/agent/subagents.py`（7 个函数：`run_persona_agent` / `run_platform_agent` / `run_question_agent` / `run_writing_agent` / `run_fact_check_agent` / `run_compliance_agent` / `run_review_dispatcher_agent`）。
- **技能库与路由器**：`app/agent/skills.py`（23 个 `SKILLS`、7 个 `AGENTS`、`select_skill(agent_id, task_text)`）。
- 原有低层能力（LLM 提示词、校验器、规则兜底、平台配置）保留在 `content_writer.py` / `templates.py`，由子 Agent 按所选 skill 调用。

## 2. 子 Agent × 技能库（23 个 skill）

| 步骤 | 子 Agent | 候选技能（子 Agent 自动检索选用） |
|---|---|---|
| 1 | 人群洞察子Agent | 预设人群画像解析 / 自定义人群语义归类 |
| 2 | 平台策略子Agent | 人群平台顺位自动匹配 / 指定平台适配校验 |
| 3 | 问题策划子Agent | 重点问题优先策略 / 自选问题子集策略 / 无重点按热度补齐（重点为空或所选无效时重新检索切换） |
| 4 | 内容写作子Agent | 小红书种草避坑体 / 知乎理性测评体 / 今日头条大白话 / 抖音口播分镜脚本 / 什么值得买导购 / B站视频脚本 / 微信公众号深度长文 / 规则模板兜底（未配 LLM 或 LLM 失败时自动切换） |
| 5 | 事实核对子Agent | 全量事实核对 / 数字参数专项 / 宣称与体验专项 |
| 6 | 合规审核子Agent | 合规与 GEO 覆盖全检 / 广告法极限词扫描 / 平台引流敏感词扫描 / GEO 覆盖度评估 |
| 7 | 人工审核调度子Agent | 人工审核队列提交 |

**技能选择方式**（`select_skill`）：子 Agent 把任务上下文（人群类型、是否自定义、是否指定平台、平台名/风格、问题模式、是否配置 LLM、核对/合规要求等）拼成检索文本，对候选技能的 `keywords` 做命中计数，`score = 0.30 + 0.12×命中数`（上限 0.99；唯一技能为 1.00），写入日志与编排记录：`命中技能名、版本、匹配度、命中关键词`。选择依据可复现、可解释，不依赖黑盒。

## 3. 编排记录（`meta_json.orchestration`）

每篇文章保存完整链路，前端可展开查看：

```json
{
  "orchestrator": {"id": "content_orchestrator", "name": "GEO 内容生产主 Agent", "version": "1.0"},
  "steps": [
    {"order": 1, "agent": {"id": "persona_analyst", "name": "人群洞察子Agent"},
     "skill": {"id": "persona_preset_profile", "name": "预设人群画像解析", "version": "1.0",
                "score": 0.9, "matched": ["预设", "画像", "..."], "reason": "命中关键词：…"},
     "summary": "…", "duration_ms": 2, "status": "success"},
    …
  ],
  "subagent_count": 7, "total_ms": 19960, "human_review_required": true
}
```

同时写入：`review_ticket`（人工审核清单、编造风险/换算提醒/合规项/覆盖数）、`compliance`（广告法极限词、平台敏感词、GEO 覆盖评估）、`human_review`（提交时间/状态），以及原有 `warnings / notes / facts_used / target_questions`。

## 4. 人工审核（强制状态机）

```
生成完成 ──▶ pending_review（待人工审核）
                 │ 审核通过(approve, 可附意见)         │ 驳回(reject, 必须填原因)
                 ▼                                    ▼
             approved（审核通过，可发布）           rejected（已驳回）
                                                   │ 修改内容 或 点「重新提交审核」
                                                   ▼
                                              pending_review（重新进入队列）
approved / rejected 后编辑任何内容（标题/摘要/正文/标签）──▶ 自动回到 pending_review（不能绕过审核）
```

- **入口限制**：文章生成/重新生成一律 `pending_review`；`PATCH /api/content/articles/{id}` 传 `status` 直接 400——状态只能经审核接口改变。
- **审核记录表 `content_reviews`**：`article_id / action(submit|approve|reject|resubmit) / reviewer / note / created_at`，每篇文章卡片可展开审核记录。
- **启动迁移**：旧版 `draft` 草稿在服务启动时统一进入 `pending_review`（本次生产 4 篇旧草稿已迁移）。
- 审核员在人工审核弹窗中可看到：标题/摘要/平台人群、编造风险提醒、换算提醒、合规与 GEO 覆盖检查、可展开正文；**驳回必须填写原因**，通过可选意见。

### 审核 API

| 方法/路径 | 说明 |
|---|---|
| `POST /api/content/articles/{aid}/review` | `{action: approve\|reject\|resubmit, reviewer, note}`；通过/驳回仅限 `pending_review`；驳回 `note` 必填；`resubmit` 仅限 `rejected` |
| `GET  /api/content/articles/{aid}/reviews` | 该文章全部审核流水（倒序） |
| `GET  /api/content/review-summary` | 各状态计数 + 待审核中含编造风险提醒的篇数 |
| `GET  /api/content/review-queue` | 待人工审核队列（按提交先后） |
| `GET  /api/content/skills` | 主 Agent / 7 子 Agent / 23 技能目录 |
| `PATCH /api/content/articles/{aid}` | 编辑内容（不允许直接改状态；已通过/驳回文章修改后自动重审并记录 `resubmit`） |

`/api/stats` 新增 `articles_pending_review`；`/api/products/{pid}/content/generate` 与 `/regenerate` 返回 `orchestrator`、`subagents`、`human_review_required`。

## 5. 前端（`#/content`）

- 顶栏：`内容生产 · 多Agent编排`；统计卡改为 **文章总数 / 待人工审核 / 审核通过 / 已驳回 / 覆盖平台**
- 工作流：`① 人群洞察 → ② 平台策略 → ③ 问题策划 → ④ 内容写作 → ⑤ 事实核对 → ⑥ 合规审核 → ⑦ 人工审核调度 → ⑧ 人工审核`
- 工作台：商品+人群 → 平台推荐（手动可覆盖）→ 问题勾选（默认重点问题，未改动时传空由「重点问题优先策略」处理；自选后传 ID 由「自选问题子集策略」处理）→ 生成并提交审核；实时日志展示主 Agent 调度、子 Agent 选技能（匹配度/关键词）
- 文章卡片：状态徽章（待人工审核/审核通过/已驳回）、`人工审核` 按钮（弹窗：自动核对摘要 + 编造风险 + 换算提醒 + 合规检查 + 正文 + 审核员/意见 + 通过/驳回）、`重新提交审核`（已驳回）、编辑/重新生成/复制/删除；筛选支持状态 + 平台 + 人群
- 卡片展开：正文 → 编造风险 → 换算提醒 → **主 Agent 编排链路（7 步：子Agent → 技能名 v版本 · 匹配分 · 耗时 · 产物摘要 · 技能命中词）** → 合规与 GEO 检查 → 引用事实 → 目标问题 → 人工审核记录

## 6. 实测记录（2026-12-22）

**本地（sqlite + 真实百炼 qwen-plus）**
- 技能路由单测 16 组全部命中（自定义/预设人群、自动/手动平台、重点/自选/无重点兜底、7 平台 + 规则兜底、全量事实核对、合规全检、审核调度）
- 编排生成：7 步全部成功，总耗时 18s；日志完整记录每次技能选择；文章 `pending_review`
- 人工审核闭环：直接 PATCH 状态 400；驳回无意见 400；通过 → 审核通过 + 记录；通过后改标题 → 自动 `pending_review` + `resubmit` 记录；驳回(填原因) → 已驳回；重新提交 → 待审核；再通过 → 通过，共 5 条审核流水
- 重新生成 → 新文章待审核（步骤 7 步）；`review-summary` / `review-queue` / 状态筛选 / `articles_pending_review` 均正确
- 无 LLM 模式：写作子 Agent 自动切换「规则模板兜底写作」skill，事实核对/合规子 Agent 正常产出

**生产（119.29.166.205:16688，v0.4.0）**
- 部署后 `content_reviews` 表自动建好；旧 4 篇草稿迁移为 `pending_review`；技能目录正常（7 子Agent / 23 技能）
- 新生成文章 #9（宝妈/家庭决策者 → 自动匹配小红书）：24s 完成 7 步编排 → `pending_review`；编排记录 7 步（人群 0.90 / 平台 0.99 / 问题 0.90 / 小红书写作 0.90 / 事实核对 0.99 / 合规 0.99 / 审核调度 1.00）；自动核对：编造风险 1 条（标题含「实测」亲历式表述）、换算提醒 2 条、合规 2 项（正文含「绝对」极限词、标题缺品牌型号）、覆盖问题 6/8
- 当前生产审核队列：5 篇待人工审核（#1/#5/#7/#8/#9），0 通过、0 驳回——等待审核员处理

## 7. 本轮踩坑（已入 PITFALLS.md）

- **G-017**：「生成后人工审核」必须由后端状态机强制：PATCH 不允许直接改状态、驳回必须填原因、通过/驳回后改内容自动重审、旧草稿迁移入队；否则前端约定容易被绕过。
- **G-018**：子 Agent「自主选技能」要可解释 + 可兜底：关键词命中打分并记录命中词与匹配度；重点问题为空/所选无效/LLM 失败时要能**重新检索切换技能**；前端默认勾选重点问题时传空 `question_ids`，让「重点问题优先策略」真正命中（否则永远走「自选问题子集策略」）。

## 8. 下一步

1. 由审核员在 `#/content` 处理 5 篇「待人工审核」：按弹窗里的编造风险/合规提醒改稿 → 改写后自动/手动重新提交 → 通过或驳回
2. 审核通过后按模块三基线优先发布（什么值得买 / 知乎 / 今日头条），再用同批重点问题在豆包 / DeepSeek / Kimi 复测提及率
3. 需要扩展时可继续加技能（如平台规则库、图片封面生成技能、发布渠道适配技能），只需在 `SKILLS` 注册并在对应子 Agent 候选中加入
