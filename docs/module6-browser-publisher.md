# 模块六：发布中心 + 浏览器发布子Agent

> 审核通过的文章 → **发布主 Agent** 编排（发布前检查 → 发布包组装 → 浏览器发布子Agent 选平台技能并生成浏览器操作计划）
> → **浏览器发布子Agent**（WorkBuddy 浏览器技能 + 本机 Chrome 登录态）执行发布 / 存草稿 → **人工确认公开发布** → 发布结果回填子Agent 落库。
> 入口：http://119.29.166.205:16688/#/publish （v0.5.0）

## 1. 发布流水线（发布主 Agent 编排）

```
                      GEO 发布主 Agent（publish_orchestrator）
                   只编排：调度 4 个子 Agent、记录技能选择、组装发布包与浏览器计划
                                        │
   ┌───────────────────┬────────────────┴──────────────────┬────────────────────┐
   ▼                   ▼                                   ▼                    ▼
发布前检查子Agent    发布包组装子Agent              浏览器发布子Agent        发布结果回填子Agent
   │                   │                                   │                    │
   │ 检索技能库         │ 检索技能库                         │ 检索技能库（8 候选） │ 检索技能库
   ▼                   ▼                                   ▼                    ▼
发布前检查          发布包组装                    小红书 / 知乎 / 今日头条 /    发布结果回填
（审核/长度/风险/   （平台版标题（超长截短）/      抖音 / 什么值得买 / B站 /
 合规/平台/标签）    摘要/正文/标签/封面建议）     公众号 / 存草稿兜底
                                                   │
                                                   ▼ 生成 11 步操作计划（plan）
                                    ┌──────────────────────────────────────────┐
                                    │ 本机 Chrome：geo-browser-publisher 技能 │
                                    │ （基于 workbuddy-browser-use 浏览器技能）│
                                    │ 打开创作页 → 确认登录 → 填标题/正文/标签 │
                                    │ → 预览核对 → ★人工确认★ → 发布 → 验证   │
                                    └──────────────────────────────────────────┘
                                                   │
                                                   ▼
                             回填 POST /result（published / draft_saved / failed）
```

- 服务端代码：`app/agent/publish_orchestrator.py`（`PUBLISH_PLAYBOOKS`、`run_preflight`、`build_package`、`generate_plan`、`prepare_publication`、`record_result`）
- 技能库：`app/agent/skills.py` 新增 `PUBLISH_ORCHESTRATOR`、`PUBLISH_AGENTS`（4 个）、`PUBLISH_SKILLS`（11 个），总计 **34 个技能**（生成 23 + 发布 11）
- 浏览器发布子Agent 候选 8 个技能：7 个平台浏览器技能 + `浏览器存草稿兜底`

## 2. 数据模型 `content_publications`

| 字段 | 说明 |
|---|---|
| article_id | 关联文章（审核通过才允许建任务） |
| platform / platform_label / account | 目标平台 key、平台名、账号备注 |
| status | `queued` 待发布 / `processing` 发布中 / `published` 已发布 / `draft_saved` 已存草稿 / `failed` 失败 / `canceled` 已取消 |
| skill_id / skill_name | 选中的浏览器发布技能 |
| preflight_json | 发布前检查 `{checks[{id,item,status,detail}], warnings, passed, summary}` |
| plan_json | 浏览器操作计划（11 步：打开创作页→登录态→发布类型→标题→正文→标签→封面→预览→提交(人工确认)→验证→回填） |
| meta_json | 发布包 `package`、`orchestration`（发布主 Agent 编排记录）、`platform_meta`（入口 URL/频道/草稿能力）、`browser_execution`、`result_report` |
| url / post_id / result_note / evidence_json | 发布结果链接、作品 ID、备注、证据列表 |
| worker / claimed_at / finished_at | 浏览器发布子Agent 标识与时间 |

## 3. 状态机与大原则

- **只有 `approved`（人工审核通过）的文章可以创建发布任务**；待审核/驳回 400。
- 发布任务按 `article + platform` 防重：同平台已有 `queued/processing/published` 任务时 400；失败/取消后可重新发布。
- **已审核/已驳回文章修改内容** → 文章自动回 `pending_review`，同时把该文章 `queued` 发布任务自动置 `canceled`（避免浏览器子Agent 发出旧稿）。
- 浏览器发布子Agent 必须：`queued → claim → processing`，执行后回调 `/result`；`published/draft_saved` 需有 `url` 或 `note`，`failed` 必填原因。
- **对外公开发布前必须由用户明确确认**（浏览器技能安全红线 + 计划第 9 步 `confirm_required: true`）：未确认只能保存草稿（`draft_saved`）或停止；微信公众号默认先存草稿，群发需管理员确认。
- 登录/验证码/风控：浏览器子Agent 必须暂停并请用户本人在 Chrome 完成登录，不得代填验证码或绕过登录。

## 4. API

| 方法/路径 | 说明 |
|---|---|
| `POST /api/content/articles/{aid}/publish` `{platform?, account?}` | 创建发布任务（发布主 Agent 同步完成预检/组包/选浏览器技能/生成计划）；`platform` 留空=文章原平台 |
| `GET  /api/publish/tasks?status=&platform=&article_id=` | 发布任务列表（含 package/plan/preflight/orchestration） |
| `GET  /api/publish/tasks/{id}` | 单个任务（浏览器子Agent 读取发布包与计划） |
| `POST /api/publish/tasks/{id}/claim` `{worker}` | 浏览器发布子Agent 领取：`queued → processing` |
| `POST /api/publish/tasks/{id}/result` `{status, url?, post_id?, note?, worker?, evidence?}` | 回填：`published / draft_saved / failed`；由发布结果回填子Agent记录并追加编排第 4 步 |
| `POST /api/publish/tasks/{id}/cancel` | 取消 `queued` 任务 → `canceled` |
| `GET  /api/publish/summary` | 各状态计数 |
| `GET  /api/content/skills` | 含 `publish_orchestrator`、`publish_agents`、全部 34 个技能 |

## 5. 平台发布剧本（`PUBLISH_PLAYBOOKS`）

| 平台 | 浏览器技能 | 创作入口 | 频道 | 标题上限 | 正文上限 | 备注 |
|---|---|---|---|---|---|---|
| 小红书 | publish_browser_xiaohongshu | https://creator.xiaohongshu.com/publish/publish?source=official | 上传图文/写笔记 | 20 字 | 1000 字 | 话题标签；标题超长自动截短 |
| 知乎 | publish_browser_zhihu | https://zhuanlan.zhihu.com/write | 写文章（专栏） | 100 字 | 无硬性 | 发布设置加 3~5 话题 |
| 今日头条 | publish_browser_toutiao | https://mp.toutiao.com/profile_v4/graphic/publish | 图文 | 30 字 | 无硬性 | 标题 5~30 字，封面可选 |
| 抖音 | publish_browser_douyin | https://creator.douyin.com/creator-micro/content/upload | 发布图文/视频 | 30 字 | 1000 字 | 描述追加 #话题 |
| 什么值得买 | publish_browser_smzdm | https://post.smzdm.com/ | 好文/写文章 | 30 字 | 无硬性 | 封面必填（4:3/3:4/1:1，需上传图片）；提交后可能进入平台审核（note 注明审核中）；无法上传封面时存草稿 `draft_saved` |
| B站 | publish_browser_bilibili | https://member.bilibili.com/platform/home | 专栏文章 | 40 字 | 无硬性 | 创作中心→专栏/文章投稿 |
| 微信公众号 | publish_browser_wechat | https://mp.weixin.qq.com/ | 图文消息 | 64 字 | 无硬性 | 必须封面；默认先存草稿，群发需管理员确认 |
| （兜底） | publish_browser_draft_fallback | — | 存草稿 | — | — | 无法直接发布/未确认/暂无权限时存草稿并回报 `draft_saved` |

发布前检查（8 项）：人工审核记录、标题长度、正文长度、未处理编造风险提醒、合规提醒、文章原平台 vs 目标平台（不一致 warn）、标签、草稿能力/账号备注。预检 warn 不阻止创建任务（文章已由人审核通过），会在前端和浏览器子Agent 计划里提示人工确认。

## 6. 浏览器发布子Agent（`skills/geo-browser-publisher/SKILL.md`）

- 已写入仓库 `skills/geo-browser-publisher/SKILL.md`，并安装到用户技能目录 `~/.workbuddy/skills/geo-browser-publisher/SKILL.md`（WorkBuddy 中可当子Agent 指令/技能调用）。
- 设计：**使用 `workbuddy-browser-use` 浏览器技能**（`mcp__browser__*` 工具、本机 Chrome 复用登录态），按任务返回的 `package / skill / plan` 执行：
  1. `GET /api/publish/tasks?status=queued` → `claim` 领取指定任务
  2. 只读发布包内容，不改写事实参数；按 plan 在实际页面用 DOM 优先方式操作（标题/正文/标签/封面/预览）
  3. 登录失效 → 暂停等用户登录（不代填验证码、不绕过风控）
  4. 点「发布」前向用户展示平台/账号/标题/摘要/预检剩余项，取得明确确认；未确认存草稿
  5. 验证成功页/作品管理 → `POST /result` 回填 `status/url/post_id/note/evidence/worker`
- 前端 `#/publish` 每个待发布任务有「复制给浏览器子Agent」按钮：复制带任务 ID + API + 技能名 + 路口 URL 的完整执行指令，可直接交给 WorkBuddy 子Agent。

## 7. 前端「发布中心」（`#/publish`）

- 统计卡：发布任务总数 / 待发布 / 发布中 / 已发布 / 已存草稿 / 发布失败
- 发布主 Agent 工作流条：`① 发布前检查 → ② 发布包组装 → ③ 浏览器发布子Agent（选平台技能） → ④ 人工确认发布 → ⑤ 结果回填`
- 「可发布文章（人工审核通过）」列表：审核通过的文章，按钮「生成发布任务」→ 弹窗选平台（默认文章原平台）/账号备注 → 创建任务
- 「发布任务队列」：平台徽章、状态、浏览器技能、发布前检查摘要、复制发布包、复制给浏览器子Agent（queued）、取消（queued）、重新发布（failed/canceled）；展开可见：发布前检查清单、发布包（平台版标题/正文/标签/封面建议）、11 步浏览器操作计划（第 9 步高亮「需人工确认」）、发布主 Agent 编排链路（4 步）、发布证据/回填
- 内容生产页：审核通过的文章卡片新增「去发布」按钮 → 跳 `#/publish`；首页统计卡新增「发布（已发布/任务）」

## 8. 实测记录（2026-12-22/23）

**本地联调（sqlite + 真实 qwen-plus）**
- 生成文章 → 待审核发布：`POST /publish` 400「仅人工审核通过…」；人工审核通过 → 创建小红书任务 201：预检 8/8 通过、发布包（标题 15 字/正文 465 字/标签 8 个/封面建议）、浏览器技能 `publish_browser_xiaohongshu`、11 步计划、编排 3 步
- 重复发布 → 400；claim → processing；result published 带 url/post_id/evidence → 状态 published，编排追加第 4 步（发布结果回填子Agent）
- 跨平台（知乎）：预检 7/8（平台匹配 warn）；取消 queued → canceled；再建 → claim → failed 无 note 400 → 带 note → failed；失败后重新发布 → 新任务 201 queued
- 已通过文章修改摘要 → 文章自动回 `pending_review`，其 queued 知乎任务自动 `canceled`；重开后再发布 400
- 技能路由单测：4 个发布子Agent / 8 个浏览器候选全部命中预期；标题 22 字 → 小红书平台版 20 字截短；catalog 34 技能
- 无头 Chrome 渲染 `#/publish` 通过（可发布列表 + queued 任务展开含计划/编排 + 历史任务）

**生产部署（v0.5.0，119.29.166.205:16688）**
- `content_publications` 表自动建好；`/api/publish/summary` 全 0；`/api/content/skills` 返回 `publish_orchestrator` + 4 个发布子Agent（浏览器发布子Agent 8 候选）+ 34 技能；`#/publish` 无审核通过文章时显示空态引导
- 当前 5 篇文章仍为 `pending_review`（#1/#5/#7/#8/#9），0 篇 approved，发布任务 0 条——等待人工审核通过后生成发布任务
- 浏览器登录态探测（本机 Chrome，2026-12-23 00:05）：小红书创作服务平台 / 知乎写文章 / 头条号 / 什么值得买社区 **均未登录**；四个对应标签页已留在用户 Chrome 中（tab 14~17），待用户登录后再执行发布

## 8.1 真实发布记录（2026-12-23 00:30~00:50，用户授权并确认公开发布）

- 渠道规则：**按项目所有者指示，小红书渠道停用发布**（`DISABLED_PLATFORMS` 硬拦截，v0.5.1）。审核处理：除小红书相关 2 篇驳回外，其余 3 篇通过（#5 知乎、#7 什么值得买、#8 今日头条），审核员记为「廖润楠」。
- 浏览器发布子Agent（Chrome + 登录态）执行 3 个任务：
  - **#1 知乎 → 发布成功**：`https://zhuanlan.zhihu.com/p/2118865450947891270`（标题/正文 890 字/话题「电风扇」填入 → 发布 → 回填 published）
  - **#3 今日头条 → 发布成功**：`https://www.toutiao.com/article/7722167742832394793/`（作品 ID 7722167742832394793；标题按平台 30 字上限截短为「299元的美的落地扇FSA40XE值不值？中老年用着省电又…」；正文平台显示 590 字；无封面；未授权同步第三方；回填 published）
  - **#2 什么值得买 → 已存草稿 draft_saved**：编辑器自动保存草稿 https://post.smzdm.com/edit/az8zg3e0 ；标题按页面实测上限 30 字截短为「美的 FSA40XE 落地扇值不值得买？299元3档50W…」，正文平台显示 795 字；发布设置必填「封面图」，当前浏览器工具无文件上传能力，停止发布并回报 draft_saved（note 写明待补封面后发布）
- `publish-summary`: `total 3 · published 2 · draft_saved 1 · queued/processing/failed 0`；`review-summary`: `approved 3 · rejected 2 · pending 0`
- 实测发现：什么值得买实际标题上限 30 字（原剧本写 50，已修正）、封面必填；公众号/其他平台发布前应以页面实测为准

## 9. 踩坑（已入 PITFALLS.md）

- **G-019**：发布链路必须继续沿用人工审核闸门：仅 approved 可建发布任务；改稿自动取消待发布任务；发布前浏览器子Agent 再要一次用户确认；不要因为「点了发布」就直接对外发出。
- **G-020**：浏览器发布不能靠死选择器/假登录：创作后台入口与 DOM 各平台差异大（且需要登录），`plan` 只作剧本（入口 URL/频道/步骤/限制），DOM 优先动态适配；未登录必须暂停等用户，不代填验证码。

## 10. 下一步

1. 用户在「内容生产」逐篇人工审核（通过/驳回调改）→ 审核通过后到「发布中心」生成发布任务
2. 在本机 Chrome 登录目标平台（小红书 / 知乎 / 今日头条 / 什么值得买；其他平台同理），登录标签页已保留
3. 触发「浏览器发布子Agent」（可复制页面上的「复制给浏览器子Agent」指令），按发布包在 Chrome 中填稿 → 用户确认 → 发布/存草稿 → 回填链接
4. 发布后按模块三基线复测豆包 / DeepSeek / Kimi 中品牌型号提及变化

## 11. 封面制作子Agent 与本地文件上传（v0.6.0，2026-12-23）

**问题**：必填封面 / 正文图片的本地文件上传被阻塞——browser skill 的合成坐标点击（`cua_click`）触发不了系统文件选择框（`<input type=file>` 需要「用户激活」）；初版只能 `draft_saved` 等人工补图。

**解决（全部落在代码 Agent）**

- **封面制作子Agent（cover_designer）**：发布主 Agent 新增第 3 步子 Agent（`app/agent/cover_maker.py`，技能 `publish_cover_compose`）。
  - 按平台 `cover_spec`（smzdm 4:3 1200×900 必填 / 知乎 16:9 / 头条 4:3 / 小红书·抖音 3:4 / 公众号 16:9 必填）用 Pillow 渲染「参数快照」封面：品牌型号带 + 售价大字 + 6 张参数卡（严格取自知识库）+ 来源脚注；脏商品名自动清洗为「品牌 型号」。
  - 接口：`GET /api/content/articles/{aid}/cover?platform=smzdm[&w=&h=]` → PNG（按需渲染）；发布包 `package.cover_api`、`meta.cover`（required/ratio/width/height/formats/generated）同步下发。
  - 编排：发布前检查 → 发布包组装 → **封面制作** → 浏览器发布子Agent（4 子Agent）；plan 第 7 步改为 `upload_cover`（带封面下载接口与上传提示）。
- **浏览器本地文件上传技能（publish_browser_local_upload）+ 工具 `tools/browser_upload_helper.py`**（Python 标准库 ctypes，无第三方依赖）：
  1. `tab_focus` 切标签页 → `helper maximize/focus --pid` 把 Chrome 置前（修正 `SW_RESTORE` 会把最大化窗口还原的问题：仅最小化时才 RESTORE）；
  2. `helper rect --pid` 取客户区尺寸换算屏幕坐标（屏幕 y = 标签页截图 y + client高 − 截图高；1080p 最大化偏移 177）；
  3. `helper native-click <x> <y> --pid` 用 `mouse_event` 真实点击「本地上传/添加图片」→ 弹出系统「打开」对话框（class `#32770`，chrome.exe）；
  4. `helper choose-file <本地PNG>` 用 `WM_SETTEXT` 填文件名 + `BM_CLICK` 点打开，验证对话框关闭（返回值 `ok/closed`）；
  5. `tab_screenshot` 确认缩略图 → 界面「设为封面图 / 插入正文」落位。
  - SKILL.md 新增 §3.1「本地文件上传（封面 / 正文配图）——原生上传流程（Windows）」，并写明失败才降级 `draft_saved`。
- **草稿续发**：`POST /api/publish/tasks/{id}/claim` 与 `/result` 放开 `draft_saved` → 补图后重新领取（processing）→ 发布成功 → 回填 `published`；原草稿记录保留。
- **镜像依赖**：`pillow==11.1.0`；Dockerfile 安装 `fonts-wqy-microhei`（容器内中文字体，封面渲染用）。

**实测（什么值得买草稿 az8zg3e0，2026-12-23 01:50~02:00）**

- `smzdm_cover.png`（1200×900 4:3）经原生上传 → 「上传图片 0 → 已上传图片 1」→ 「设为封面图」→ 编辑封面图弹窗「确认」→ 发布设置显示封面缩略图。
- 点「发布」toast：**「正文至少添加一张图片」** → 右侧「添加图片」→ 原生点击上传 / 复用已上传图片「插入正文」→ 底部「图片: 1 张」；补填充图片说明；添加话题「电风扇选购指南」「如何挑选合适电风扇」。
- 再次「发布」→ **「提交成功 · 可在个人中心查看内容审核状态」** → 个人中心 `smzdm.com/user/?tab=article` 显示**已发布**，链接 **https://post.smzdm.com/p/az8zg3e0/**。
- 本地（sqlite + TestClient/http）验证：cover 接口 200 PNG（1200×900 / 600×450；非法平台 400）、4 步子 Agent 编排、plan 第 7 步 `upload_cover`、claim → draft_saved → claim → published → 再 claim 400、技能库 36（生成 23 + 发布 13）/ 发布子Agent 5。

## 12. 批量发布与发布队列（v0.7.3，2027-01-02）

### 12.1 批量生成发布任务

- **接口**：`POST /api/publish/tasks/batch`；请求 `{article_ids:[int], platform:"", account:""}`；单次上限 50 篇。`platform` 留空 = 每篇按文章原平台；指定 platform = 全部投该平台（先校验平台可用，停用渠道直接 400）。
- 行为：逐篇复用单篇发布任务的完整校验（approved、审核版本一致、当前知识库事实核验通过、绑定文章版本/哈希与商品快照、幂等键防重），按篇提交；返回 `{total,created,failed,tasks:[{article_id,ok,task|error}]}`。
- 幂等：同一批重复调用返回同一批任务，不会重复建任务；已停用平台/未审核文章在结果中逐篇报错。
- 前端发布中心：已通过文章新增勾选框 + 「全选可发布文章 / 批量生成发布任务」；已停用平台（小红书）置灰不可选。

### 12.2 发布队列（FIFO · 同平台串行）

- `GET /api/publish/queue?limit=30`：返回 `{total_queued, queued:[...], processing:[...], cooldown_seconds, rule}`，`queued` 按 `created_at ASC, id ASC` 排序（FIFO）。
- `POST /api/publish/queue/next`：请求 `{worker, platform?}` → 原子领取下一个可执行任务，返回 `{task, queue_remaining}`；无可领任务时 `task=null`。
  - 只领取 `queued`；`draft_saved` 草稿不进队列，仍需按任务 id `POST /api/publish/tasks/{id}/claim` 续发；
  - 同一平台同时只允许 1 个 `processing` 任务，队列会自动跳过该平台的其它任务、先领取其它平台；
  - 平台冷却：环境变量 `PUBLISH_PLATFORM_COOLDOWN_SECONDS`（默认 0）；设置后同平台两次发布（上次 `published` 的 `finished_at` 起算）未满冷却时间会被跳过；
  - 领取前校验文章版本/快照绑定，失效任务自动作废并继续尝试下一个；条件 UPDATE 原子领取防并发（进程内加锁保证同平台串行判断）；
  - `claim` / `queue/next` 共用同一领取函数，单任务与队列行为一致。
- 前端发布中心新增「发布队列」卡片：展示排队中/发布中顺序与剩余数量、「领取下一个任务」按钮、「复制队列执行指令」（让浏览器发布子Agent 循环 `queue/next → 执行 → result`，直到 `task=null`）；`processing` 状态任务也可复制执行指令。
- 仍保留人工确认闸门：浏览器子Agent 对外发布前必须取得人工确认，未确认只能保存草稿并回填 `draft_saved`。

### 12.3 回归

- `tests/test_batch_review_publish.py`：批量审核通过/驳回/不存在文章、同质标题阻断与改标题再审、批量建任务与幂等、FIFO 队列与同平台串行、并发 `queue/next` 只领取一个、未审核/停用平台拒绝；全量 `pytest tests -q` → **70 passed**。
