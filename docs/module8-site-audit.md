# 模块八：站点 / 官方页 GEO 就绪度审计（v0.7.3）

> 目的：GEO 不只靠“多平台发稿”。AI 引擎要引用品牌，前提是官网/官方参数页可被 AI 爬虫抓取、可被解析、可被摘取。本模块提供只读的站点就绪度体检，补齐 `docs/requirements-v0.7-refactor.md` 之外长期缺失的「自有信源 + 技术基础」环节。

## 1. 入口

- 后端：`POST /api/geo/site-audit`，请求体 `{"url": "https://品牌官网/商品参数页"}`
- 前端：效果监测页（`#/effect`）底部「站点 / 官方页 GEO 就绪度审计」卡片，输入 URL → 开始审计
- 实现：`app/agent/site_audit.py`（`audit_url` / `parse_robots` / `bot_blocked` / `_jsonld_types`）

## 2. 检查项与权重

| 检查项 | 权重 | 通过条件 | 为什么影响 GEO |
|---|---|---|---|
| HTTPS 访问 | 5 | 最终地址为 https | 安全与可信基线 |
| 页面可访问（HTTP 2xx） | 10 | 匿名 GET 返回 2xx | AI 爬虫抓不到就无法引用 |
| robots.txt 放行 AI 爬虫 | 15 | 10 个主流 AI 爬虫未被全站禁止（专属组优先于 `*` 组） | 被 `Disallow: /` 挡住的官网等于对 AI 隐身 |
| llms.txt | 10 | 根目录 `/llms.txt` 可访问且非 HTML | 给 AI 的站点/产品说明书入口 |
| sitemap.xml | 10 | `<link rel=sitemap>` 或 `/sitemap.xml` 可访问 | 帮助发现官方页面 |
| JSON-LD 结构化数据 | 15 | 含 Product / FAQPage / Article / Organization / HowTo / Review / SoftwareApplication / BreadcrumbList / WebPage 等关键类型 | 让品牌、型号、参数、FAQ 以机器可读方式呈现 |
| 标题 / 摘要 / H1 / canonical | 10 | 四项齐全（缺 1~2 项为提醒，缺 3+ 为失败） | 页面主题与问答匹配、避免重复内容 |
| 允许索引（无 noindex） | 5 | meta robots / X-Robots-Tag 不含 noindex | 被 noindex 的页面不会进入检索，更不会进入 AI 答案 |
| 正文可提取文本量 | 10 | 去标签正文 ≥500 字（≥200 提醒，<200 失败） | 纯图片/纯 JS 内容 AI 无法摘取 |
| 答案结构 | 10 | H2/H3 ≥2、列表项 ≥3、表格 ≥1、FAQ 命中，四选二 | 便于 AI 摘取独立答案段落 |
| 作者 / 更新时间信号 | 0 | 仅信息项：meta author、`<time>`、JSON-LD datePublished/dateModified | E-E-A-T 可信度参考 |

- 评分：`score = round(100 × Σ(权重 × 得分系数) / Σ权重)`；pass=1、warn=0.5、fail=0；信息项不计分。
- 等级：A ≥85、B ≥70、C ≥50、D <50。
- 抓取失败（超时/网络错误）返回 `score=0`、`error` 字段；非法 URL/localhost/内网 IP 返回 400。

## 3. 输出结构

```json
{
  "url": "https://example.com/product/1",
  "final_url": "https://example.com/product/1",
  "fetched_at": "2027-01-02T01:40:00",
  "score": 85,
  "grade": "A",
  "counts": {"pass": 9, "warn": 1, "fail": 1, "info": 1},
  "checks": [
    {"id": "robots_ai", "name": "robots.txt 放行 AI 爬虫", "weight": 15, "status": "pass", "detail": "…", "recommendation": "…"}
  ],
  "summary": "得分 85/100（A） · 通过 9 项 · 提醒 1 项 · 失败 1 项",
  "error": ""
}
```

## 4. 使用建议

1. 先审计官网/官方旗舰店/官方参数页（owned 信源），把 `robots`、`llms.txt`、`JSON-LD`、FAQ/参数表补齐；
2. 再把第三方权威来源（媒体评测、检测报告、百科/问答）作为外部信源，而不是只在 UGC 平台自说自话；
3. 审计结果与「有效覆盖」结合看：发了多少篇 → 收录多少 URL → 被 AI 引用多少 URL → 答案里品牌/型号/首推变化；
4. 不要让 AI 写手编造「实测」：无已核验实测数据时，`validate_article` 会直接阻断（见 `docs/module4-content-agent.md` §13.2）。

## 5. 回归测试

- `tests/test_site_audit.py`：全绿 100 分、GPTBot 全站禁止失败并点名、noindex/无 JSON-LD、内网/localhost/空 URL 400、抓取失败 score=0。
