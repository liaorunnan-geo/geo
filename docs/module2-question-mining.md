# 模块二：用户问题挖掘（消费者会问 AI 的问题）

> GEO 系统第二个功能模块：**基于商品知识库调用 LLM**，挖掘消费者会直接问 AI 助手（豆包 / DeepSeek / 腾讯元宝 / Kimi / ChatGPT 等）的购买问题，按 7 类用户意图建问题库；第一轮 30~50 个候选，自动选出最匹配产品优势的 5~10 个**重点问题**（供后续模块三：AI 答案监测 / 内容生成使用）。

## 1. 七类用户意图（`templates.QUESTION_INTENTS`）

| 意图 | 典型问题 |
|---|---|
| 价格 | 200 元以内电风扇推荐？ |
| 静音 | 晚上睡觉用什么风扇比较安静？ |
| 节能 | 开一晚上比较省电的风扇有哪些？ |
| 场景 | 学生宿舍适合买什么电风扇？ |
| 对比 | 直流变频风扇和普通风扇哪个好？ |
| 选购 | 性价比高的落地扇有哪些？ |
| 功能 | 支持定时关机的静音风扇有哪些？ |

## 2. 生成流程（`app/agent/question_miner.py`）

```
商品知识库（products + product_params 六类参数，唯一事实源）
  → build_product_context() 组装事实上下文
  → 调用 LLM（OpenAI 兼容 /chat/completions：qwen-plus@阿里云百炼）
       Prompt 要求：30~50 个口语化真实问题；7 类意图每类 4~8 个（单类≤8）；
       每条带 intent / question / advantage（对应本品哪个优势·引用知识库事实）/
       rationale / priority(0-100) / is_key（最匹配本品优势的 5~10 个标 true）
  → 解析校验（_normalize_items）：
       · 意图必须合法（否则归「选购」）；去重；上限 50；
       · 单类超 8 个按优先级裁剪（裁后仍≥30 才裁）；
       · 重点问题收敛到 5~10 个：超 10 按优先级保留 10，不足 5 用高分补
  → 未配 LLM / LLM 失败 → 回退 rule_mining() 规则模板（30+ 个，按产品事实填充）
  → 写入 user_questions 表（source=llm/rule），与已有问题去重追加
```

**防编造约束**：Prompt 明确「唯一事实来源是知识库，不得编造知识库里没有的参数/数据」；`advantage` 只允许引用知识库事实或「通用」；「反向要求」禁止蹭知识库没有的卖点（没有"遥控"就不出现遥控问题）。

**实测**（2026-12-22，美的 FSA40XE，qwen-plus）：生成 49 个有效问题 / 重点 10 个；意图分布 价格7 静音6 节能6 场景8 对比8 选购8 功能6；耗时约 80s（后台任务+轮询日志）。

## 3. 数据模型（`user_questions` 表）

| 字段 | 说明 |
|---|---|
| product_id | 所属商品（CASCADE） |
| intent | 价格/静音/节能/场景/对比/选购/功能 |
| question | 问题文本 |
| advantage | 对应本品优势/参数（知识库事实） |
| rationale | 为什么消费者会问 |
| priority | 0-100 热度×匹配度 |
| is_key | 是否重点问题（每商品最多 10 个，API 强制） |
| source | llm / rule / manual |

## 4. API 一览

- `POST /api/products/{pid}/questions/generate` → 创建采集任务（input_type=question_mining，复用 jobs 轮询）
- `GET  /api/products/{pid}/questions` → 本品问题库（重点在前，按意图/优先级排序）
- `POST /api/products/{pid}/questions` → 手动添加（intent 校验；重点上限强制 10）
- `PATCH /api/questions/{qid}` → 编辑（问题/意图/优势/理由/优先级/重点切换）
- `DELETE /api/questions/{qid}`、`DELETE /api/products/{pid}/questions`（清空重来）
- `GET  /api/questions?intent=&key_only=&product_id=` → 跨商品问题库
- `GET  /api/stats` 新增 `questions_total / questions_key`

## 5. 前端

- 侧栏新增 **「用户问题库」**（`#/questions`）：统计卡（问题总数 / 重点问题 / 覆盖意图 n/7 / 涉及商品）+ 意图筛选 + 仅看重点 + 重点问题置顶高亮
- **商品详情页**新增「用户问题挖掘」卡片：`AI 挖掘问题` 按钮（实时任务日志）、共 N 个 · 重点 K 个、★ 重点问题区、其他候选、每条可勾选「重点」/编辑/删除、「手动添加」、清空

## 6. LLM 配置（服务器 `.env`；凭据在统一机密仓库 `liaorunnan/medical-secrets` → `geo/geo.env`，禁止写入本仓库）

- `LLM_API_KEY`：阿里云百炼兼容模式 Key（复用所有者现有 key；真实值只在统一机密仓库 `geo/geo.env`）
- `LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1`
- `LLM_MODEL=qwen-plus`
- 该配置同时激活模块一的 LLM 参数抽取路径（重跑采集时走 LLM；规则兜底仍在）
- 图片多模态识别需换成多模态模型（如 qwen-vl-plus）后再验证

---
*创建于 2026-12-22*
