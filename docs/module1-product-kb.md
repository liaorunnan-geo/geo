# 模块一：商品信息采集与商品知识库

> GEO 系统第一个功能模块：把商品参数系统地采集、结构化、核验后沉淀为知识库，供后续「用户问题挖掘 / 内容生成」使用。
> **核心红线：每个参数必须带「数据来源」与「测试条件」；原文没有的测试条件留空，不编造。**

## 1. 六类信息模板（以电风扇为例，定义在 `app/templates.py`）

| 信息类别 | 字段 |
|---|---|
| 基础信息 | 品牌、型号、名称、售价、上市时间 |
| 技术参数 | 功率(W)、尺寸(mm)、重量(kg)、风量(m³/min)、噪声(dB)、扇叶数量(片)、电机类型 |
| 产品功能 | 摇头、定时、遥控、风速档位、智能控制 |
| 核心卖点 | 静音、节能、大风量、易拆洗、便携 |
| 适用场景 | 卧室、客厅、宿舍、办公室 |
| 证明材料 | 产品说明书、检测报告、实测数据、真实用户评价、商品链接 |

## 2. 数据从哪来、怎么进系统

| 来源 | 系统入口 | 说明 |
|---|---|---|
| 商品详情页链接（官网等可抓页面） | 采集面板「商品链接」 | Agent 用 httpx 抓取 + BeautifulSoup 提正文；京东/淘宝等反爬页会被识别并提示改走文本 |
| 淘宝/京东/天猫详情页、客服问答 | 「粘贴文本」 | 在浏览器打开商品页 → 复制全文 → 粘贴；绕过反爬最稳的方式 |
| 产品规格书 / 说明书 PDF | 「上传文件」PDF | pdfplumber 解析抽文本 |
| 规格表 Excel / CSV | 「上传文件」.xlsx / .csv | openpyxl / csv 解析 |
| 宣传图片（OCR/多模态） | 「上传文件」图片 | 需在服务器 `.env` 配 `LLM_API_KEY`（多模态模型）；未配置时任务会明确报错提示改走文本/PDF |
| 人工录入 | 新建商品 / 页面内添加参数 | 来源标「人工录入」，仍需填数据来源 |

## 3. 处理流程（采集 Agent：`app/agent/`）

```
输入（链接/文本/PDF/Excel/图片）
  → fetcher / parsers 取文本
  → 提取：配置了 LLM_API_KEY 走大模型抽取（严格 JSON、逐条带原文依据），否则走内置风扇规则正则提取（extractor.py）
     └ LLM 与规则结果合并：LLM 为主，规则补齐漏项
  → normalizer 清洗标准化（单位归一 瓦→W、分贝→dB、去重、空白规整）
  → 落库：生成/追加商品「草稿」，参数一律 verified=false 等待人工核验
  → 人工审核：逐条核对打勾 → 提交审核 → 通过入库 / 驳回
```

规则提取器（无 LLM 时）产出示例：
- `功率 = 55 W`，来源 `原文摘录：…额定功率：55W…`，测试条件空（原文没写）
- `噪声 = 35 dB`，来源原文摘录，测试条件 `距风扇1米处测得`（仅取同一行紧邻表述，避免误挂）
- 兼容两类排版：句子型「额定功率：55W」与官网表格型「额定功率（W）\n50」「长452x宽400x高1350」
- 扫描版 PDF（无文字层，<200 字）直接报错并提示改用多模态 LLM / 人工录入，不产垃圾数据

**实测样例**（2026-12-22）：美的商城官网 FSA40XE 商品页链接采集 → 抓取 5308 字 → 提取 10 条参数（功率 50W、噪声 65dB、风量 54m³/min、尺寸 452×400×1350mm、重量 5.3kg、扇叶 3 片、3 档等），每条带原文摘录，完整度 35%。

## 4. 数据模型（PostgreSQL，`app/models.py`）

| 表 | 关键字段 |
|---|---|
| `products` | name / brand / model / category / price / release_date / **status**(draft→pending_review→verified/rejected) |
| `product_params` | category(六类) / key / value / unit / **source** / source_url / **test_conditions** / **verified** |
| `product_evidence` | type / title / url / note（说明书、链接、图片等实体证据） |
| `collection_jobs` | input_type / input_value / input_summary / status / log（采集 Agent 任务日志） |
| `audit_logs` | action(submit/approve/reject/reset) / detail |

知识完整度 = 已覆盖模板字段数 / 模板总字段数（31 项）。

## 5. API 一览（前缀 `/api`，FastAPI 自动文档在 `/docs`）

- `GET /meta` 模板与状态字典
- `GET/POST /products`、`GET/PATCH/DELETE /products/{id}`
- `POST /products/{id}/params`、`PATCH/DELETE /params/{id}`（含 verified 核对）
- `POST /products/{id}/evidence`、`DELETE /evidence/{id}`
- `POST /products/{id}/audit`（action: submit/approve/reject/reset）
- `POST /collect`（url/text）、`POST /collect/upload`（pdf/xlsx/csv/png/jpg/webp，≤25MB）→ 返回 job id
- `GET /jobs`、`GET /jobs/{id}`
- `GET /stats`

## 6. 使用方式

浏览器打开 **http://119.29.166.205:16688** ：
1. 采集面板选「商品链接 / 粘贴文本 / 上传文件」→ 实时看 Agent 日志 → 自动跳转到生成的商品草稿
2. 商品详情页逐条核对：核对勾选、行内编辑（值/单位/来源/测试条件）、增删参数、补充证明材料
3. 「提交审核」→ 待审核 → 「通过入库」/「驳回」；审核动作全部留痕

## 7. 大模型配置（可选）

服务器 `/home/ubuntu/geo/.env`（完整变量见统一机密仓库 `liaorunnan/medical-secrets` → `geo/geo.env`；业务仓库只保留不含真实值的 `.env.example`）：

- `LLM_API_KEY`：为空 = 走内置规则提取器；填上 = LLM 抽取 + 图片多模态识别
- `LLM_BASE_URL` / `LLM_MODEL`：OpenAI 兼容接口地址与模型名（示例见 `.env.example`）

注意：图片识别需要多模态模型（LLM_MODEL 相应切换）。

## 8. 部署

- 代码：`app/`（`static/` 前端 SPA、`agent/` 采集 Agent），PostgreSQL 存 `DATABASE_URL` 指向的库
- 上传文件落服务器卷 `geo_uploads:/srv/uploads`
- push main → GitHub Actions 自动 rsync + `docker compose up -d --build`（同一 16688 服务，无新端口）

---
*创建于 2026-12-22*
