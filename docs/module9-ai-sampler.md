# 模块九：国内 AI 采样 worker（v0.8）

> 参考 `https://github.com/liaorunnan/paocong` 的 agent-browser 封装与本地工作台思路。
> 文件：`app/agent/ai_sampler.py`；测试：`tests/test_ai_sampler.py`。

## 1. 为什么是本地 worker

- 国内 AI 引擎（豆包/DeepSeek/Kimi/元宝/文小言）网页端需要登录态与人工验证码；云端 GEO 服务（腾讯云）没有可信登录 profile。
- 架构：**本机 worker** 用 `agent-browser` 驱动本机 Chrome（持久 profile），采到回答后调 GEO API 入库；GEO 云端只负责 API/分析/展示。
- 首次运行必须带 `--headed`：在打开的 Chrome 里人工完成登录/验证码，profile 会保留（默认 `data/sampler-profile`，已加入 .gitignore，禁止提交）。
- worker 遇到登录/验证码会抛 `LoginRequired`；`--headed` 下交互式运行会等待人工完成后重试一次；`--no-interactive` 则记录失败。**不绕过平台风控、不自动打码**。

## 2. 从 paocong 复用的部分

| paocong | 复用方式 |
|---|---|
| `backend/browser.py` | `locate_browser()` 找 agent-browser；`AgentBrowser` 以参数列表调用 `--session/--json/--headed/--profile/--executable-path`，`open` / `eval -b` / `screenshot` / `close`，超时与错误清理 |
| `backend/config.py` | 密钥/数据目录/headed 约定；本 worker 数据目录 `data/` |
| `backend/deepseek_web.py` | 后续可用 DeepSeek `/v1/tools/` Search/Fetch 做收录核验（本期未接入） |
| `README` 经验 | 验证码人工处理、独立 profile、单进程串行、失败不编造 |

## 3. 引擎配置（豆包优先）

| key | 名称 | 入口（可能改版，按实际调整） |
|---|---|---|
| `doubao`（默认第一位） | 豆包 | https://www.doubao.com/chat/ |
| `deepseek` | DeepSeek | https://chat.deepseek.com/ |
| `kimi` | Kimi | https://www.kimi.com/ |
| `yuanbao` | 腾讯元宝 | https://yuanbao.tencent.com/chat/ |
| `wenxiaoyan` | 文小言 | https://yiyan.baidu.com/ |

选择器集中在 `ENGINES`（入口 URL、新对话文案、输入框选择器、发送按钮文案、回答容器选择器）。页面改版时只改配置；失败会记录 `input_not_found / login_required / AnswerTimeout / HTTPError`，不会编造。

## 4. 运行命令

```powershell
cd geo
# 查看引擎
python -m app.agent.ai_sampler --list-engines
# 只打印任务矩阵，不启动浏览器、不写数据
python -m app.agent.ai_sampler --product-id 1 --dry-run
# 首次：单引擎单问题单次，有头模式人工登录/验证器
python -m app.agent.ai_sampler --product-id 1 --engines doubao --repeats 1 --limit-questions 1 --headed
# 基线：豆包/DeepSeek/Kimi × 重点问题 × 3 次
python -m app.agent.ai_sampler --product-id 1 --engines doubao,deepseek,kimi --repeats 3 --phase baseline --headed \
    --base-url http://119.29.166.205:16688
# 发布后复测（24~72h）
python -m app.agent.ai_sampler --product-id 1 --engines doubao,deepseek,kimi --repeats 3 --phase post \
    --test-batch post-20270103 --base-url http://119.29.166.205:16688
```

- 默认只取重点问题（`is_key=true`）；没有重点问题会退回全部问题；`--all-questions` 强制全部；`--question-ids 1,2` 指定问题；`--limit-questions N` 限前 N 个。
- `--base-url` 或环境变量 `GEO_BASE_URL`（默认 `http://127.0.0.1:16688`）。
- 产出：`data/sampler_output/<test_batch>/summary.json` + 每个样本截图 `engine-q<qid>-s<idx>.png`。
- 默认无头；首次/登录/验证码用 `--headed`。headless 时遇登录只记录 `login_required`。

## 5. 采样流程

1. `GET /api/products/{pid}/questions` 拉问题（默认重点问题）；
2. 构建矩阵：**引擎（豆包优先）→ 问题 → sample_index 1..N**；
3. 每个引擎创建一个持久 session/profile 的浏览器；每个样本：`new_chat`（打开入口→点新对话）→ 输入问题并等发送按钮出现→点击发送（找不到则 Enter）→ 轮询抽取回答（稳定 3 次且非生成中）→ 截图；
4. 回答文本 + 引用（回答容器内 `a[href^=http]`，转成 `站点|标题|链接|sampler`）→ `POST /api/ai-analysis/runs`：
   `engine=豆包/DeepSeek/...`、`question_id`、`phase`、`test_batch`、`sample_index`、`source=sampler`、`search_enabled=true`；
5. 结果写 `summary.json`，统计成功/失败；单个失败不拖垮整批。

**要求**：在执行采样前请在浏览器里确认已开启「联网搜索」（不同引擎默认可能不同）；worker 目前不会自动切换搜索开关，避免误点。

## 6. 已知限制（必须知道）

- **豆包匿名不能对话**：2027-01-02 实测，未登录打开豆包能加载输入框（ProseMirror contenteditable），输入后发送按钮 `chat_input_send_button` 出现；点击发送会被重定向到 `?from_logout=1`。worker 已能识别为 `LoginRequired`；需 `--headed` 人工登录后再跑。
- 目前只有本机 `agent-browser` + `example.com` 的 wrapper 冒烟通过；豆包「登录后回答抽取」、DeepSeek/Kimi/元宝/文小言的选择器**尚未在真实登录态下逐项验收**，首次使用请 `--headed --repeats 1 --limit-questions 1` 逐个引擎验证，必要时按实际 DOM 改 `ENGINES.answer_selectors` / `input_selectors` / `send_texts`。
- 回答抽取取「选择器命中的最长文本块」；命中不到时回退 `document.body` 文本（`fallback=true`），可能包含页面噪声——批量前请检查 `fallback` 标记。
- 不自动切换联网搜索；不绕过登录/验证码/风控；不采集私有/登录后不可见内容。
- 尚无服务端定时任务；`--phase post` 需在发布后 24~72h 手动执行；DeepSeek Search/Fetch 收录核验未接。
- 当前 `source=sampler` 已在 API 允许；`sample_meta`（profile/模型/UA/耗时等）尚未入库。

## 7. 测试与真机验证

- `tests/test_ai_sampler.py`（4 项）：矩阵顺序/sample_index、citations/payload 字段、用假浏览器/假 API 完整跑 `run_sampler` 并验证 4 条 POST/截图/summary、API 接受 `source=sampler`。
- 真机：`AgentBrowser` 打开 `https://example.com/` → `document.title` = `Example Domain`；豆包页面探针：输入框 1 个（ProseMirror）、发送按钮 `chat_input_send_button`、匿名发送 → `from_logout=1` → `LoginRequired`。
- 全量：`python -m pytest tests -q` → **82 passed**。

## 8. 2027-01-02 探针补充

- DeepSeek：`https://chat.deepseek.com/` 未登录重定向到 `/sign_in`，页面无输入框（需登录）；
- Kimi：`https://www.kimi.com/` 未登录页面有输入框但发送后触发 `LoginRequired`（需登录）；
- 豆包：匿名可打开、输入 ProseMirror、发送按钮异步出现，点击发送被重定向 `?from_logout=1`；worker 已识别 `LoginRequired`。
- 结论：三个主要引擎的真实「登录后回答抽取」选择器仍需在人工登录态下按 `--headed --repeats 1 --limit-questions 1` 逐项验收；失败会明确记录，不会编造答案。
