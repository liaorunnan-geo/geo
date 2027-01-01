# 模块十：信源库（v0.8）：自有/第三方/UGC 信源结构

> 文件：`app/agent/source_registry.py`、`app/models.py::GeoSource`、`app/main.py` 信源库接口；前端 `#/sources`。
> 测试：`tests/test_sources.py`。参考视频：三层信源（网页爬虫层 / 字节生态层 / 二次信源）+ 一致性·交叉验证。

## 1. 解决什么

之前只有「发布 → 收录 → 引用」的有效覆盖，缺信源台账：不知道哪些是自有官方页、哪些是第三方权威源、哪些是 UGC 平台；也没法回答「AI 引用的是媒体还是我自己的稿」。本模块新增 `geo_sources` 信源库，提供：

- 信源 CRUD + 按 `source_type`（owned/third_party/ugc）、`status` 过滤与汇总；
- 从 AI 分析 citations **自动发现候选信源**（按域名聚合、去重、分类、写 planned）；
- **官方页 GEO 修复包**（只基于已核验事实）：robots.txt / llms.txt / JSON-LD（Product/FAQPage/Organization）/ 页面文案大纲 / 检查清单；
- 前端 `#/sources`：信源台账、类型统计、状态维护、AI 引用次数、收录状态、修复包弹窗复制。

## 2. 数据模型（`geo_sources`，启动自动建表）

`id, product_id, source_type(owned/third_party/ugc), source_kind(official_site/official_store/spec_page/review/media/encyclopedia/qa/ecommerce/ugc_platform/other), platform, domain, name, url, status(planned/contacted/published/indexed/cited), target_question_ids_json, article_id, publication_id, owner, notes, last_checked_at, created_at, updated_at`

- `source_type`/`source_kind`/`status` 非法值返回 400；`domain` 由 URL 自动提取；
- 列表响应附带 `cited_count`（遍历该商品 AI runs 的 citations 匹配 url 或 domain）与 `index_status`（最近收录监测，按 url/publication_id 匹配）；
- summary：`by_type`、`by_status`。

## 3. 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/products/{pid}/sources?source_type=&status=` | 列表 + summary + cited_count/index_status |
| POST | `/api/products/{pid}/sources` | 新增信源（`SourceCreate`） |
| PATCH | `/api/sources/{sid}` | 更新类型/状态/URL/备注/关联等；状态 indexed/cited 时更新 last_checked_at |
| DELETE | `/api/sources/{sid}` | 删除 |
| POST | `/api/products/{pid}/sources/discover-from-citations` | 从 AI 引用发现第三方/UGC 候选（按域名聚合；跳过已存在域名与已发布的我方 URL）；返回 created/skipped/sources |
| POST | `/api/products/{pid}/sources/official-fixpack` | `{url?}` 生成官方页修复包；不传 url 时取商品证据/参数的 source_url，没有则用 `your-domain.example` 占位并提示 |

## 4. 分类规则（`source_registry.classify_domain`）

- 百科：baike.baidu.com / baike.sogou.com / wikipedia.org / baike.com / baike.so.com → `encyclopedia`（third_party）；
- 问答/社区：zhihu.com / 百度知道 / 贴吧 / 问问 / quora → `qa`（归 ugc）；
- 电商：jd/tmall/taobao/pinduoduo/suning/vip/amazon → `ecommerce`（third_party）；
- UGC 平台：小红书/抖音/B站/头条/值得买/微博/公众号/快手/豆瓣 → `ugc_platform`（ugc）；
- 媒体/新闻：gov.cn/xinhuanet/people/chinanews/thepaper/36kr/sina/sohu/163/qq/ifeng/caijing/yicai/jiemian/huxiu/tmtpost/cctv/… → `media`（third_party）；
- 其他 → `other`（third_party）；平台映射 zhihu/toutiao/smzdm/bilibili/douyin/xiaohongshu/wechat/douban/weibo/baijiahao/xueqiu/linkedin/zsxq。

## 5. 官方页修复包（`build_official_fixpack`）

只使用 `verified=True` 且非 conflict 的已核验参数（`factlib.build_verified_facts`），输出：

- `robots_txt`：`User-agent: * Allow: /` + sitemap（注明可追加 GPTBot/OAI-SearchBot/PerplexityBot/Bytespider/Baiduspider 等单独声明）；
- `llms_txt`：品牌/型号/官方商品页/sitemap + 已核验参数 + FAQ + 最后更新；
- `jsonld` / `jsonld_text`：`Organization`、`Product`（brand/model/sku/url/additionalProperty/offers 数字价）、`FAQPage`（价格 + 已核验参数问答）；
- `page_md`：问题式标题 + 结论 + 核心参数表（值/测试条件/来源）+ FAQ + 适用边界 + 来源与更新；
- `checklist`：部署 canonical/sitemap、robots、llms.txt、JSON-LD、服务端可读、作者/日期、复跑站点审计 ≥85；
- `placeholder_domain`：无官方链接时为 true，提醒替换占位域名；`note` 提醒只基于已核验事实、人工确认后部署。

**不自动部署/改写官网**，只生成修复包。

## 6. 前端（`#/sources`）

- 商品选择 + 类型统计（总数/自有/第三方/UGC/已发布·收录·被引）；
- 输入官方 URL → 生成修复包；弹窗展示 robots/llms.txt/JSON-LD/页面文案/检查清单，可逐项复制；
- 「从 AI 引用生成候选」按钮；
- 新增信源表单（类型/细分/名称/URL/平台/备注）；
- 台账表：类型、名称/链接、平台、状态下拉（PATCH）、AI 引用次数、收录状态、备注/删除。

## 7. 已知限制

- 第三方联系/发稿/评测/官媒投放无法自动完成，仍需人工；系统负责候选发现、任务和状态跟踪（`notes`/`status`）；
- `cited_count` 是引用记录中出现次数（按 run 计数），不是精确的引用份额；`index_status` 取最近一条收录监测，未接自动收录核验；
- 修复包不含真实审核/发布，不能替代人工事实核对；`Product` 的 `offers` 仅在价格为纯数字时生成；
- 尚未把 `geo_sources` 接入 `geo_strategy` 内容策略与 `coverage.by_source_type`（后续可做）；
- 无多品牌/权限隔离；`#/sources` 依赖公网服务无鉴权，后续需加登录/Token。

## 8. 测试

`tests/test_sources.py`（4 项）：信源 CRUD/过滤/summary/非法值；从 AI citations 发现候选并去重（知乎→ugc/qa、新浪财经→third_party/media、cited_count=2）；官方页修复包只用已核验事实（未核验 4321 m³/min 不出现）、JSON-LD 类型/价格、占位域名；域名分类规则。全量 `pytest tests -q` → **82 passed**。

## 9. v0.9 接入策略与覆盖（2027-01-02）

- `geo_strategy.source_structure(db, product_id)`：信源总数、by_type（owned/third_party/ugc）、by_status、sources（最近 20 条）、gaps（缺自有官方页/缺第三方信源及动作）；`build_content_strategy` 返回 `source_structure`，并按重点问题推断意图维度传给 `recommend_platforms`（`channel_strategy.dimension/_label/_channels`）；
- `content_writer.format_strategy_brief` 注入「信源结构」摘要（仅作渠道/信源参考）；内容页 GEO 策略卡显示信源结构计数与缺口、渠道首选及意图维度；
- `effect_monitor.compute_coverage(..., sources)` 新增 `by_source_type`（按 source.publication_id / URL 匹配；未登记默认 ugc）；效果页有效覆盖卡片新增来源类型表；
- 测试：`tests/test_v09_geo_metrics.py::test_content_strategy_includes_source_structure_and_dimension`、`test_sov_wilson_and_coverage_by_source_type_units`；全量 **88 passed**。
