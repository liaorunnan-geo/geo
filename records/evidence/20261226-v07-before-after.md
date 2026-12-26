# v0.7 修改前后对比证据（2026-12-26，本地实测）

> 修改前 = 提交 `1efc4d5`（v0.6.0）代码 `git archive` 导出后在本机虚拟环境运行；
> 修改后 = 当前 v0.7 代码 / 自动化测试（`pytest tests -q`：44 passed）。

## 1. 商品信息采集（extractor / normalizer）

输入 A：`某落地扇\n一个夏天电费0.69元`
| 项目 | 修改前 | 修改后 |
|---|---|---|
| product.price | `0.69`（把电费当售价） | 无售价（不提取）；售价 199 元文本正确取 199 |

输入 B：`美的 FSA40XE 落地扇\n售价199元\n一个夏天电费0.69元\n不支持遥控\n1档噪声26.6dB，共12档\n低档噪声26dB，高档噪声55dB\n额定功率50W`
| 项目 | 修改前 | 修改后 |
|---|---|---|
| 不支持遥控 | 遥控=`支持` | 遥控=`不支持`（保留原文证据） |
| 风速档位 | `1档`（把 1 档测试条件当总档位） | `12档`；噪声测试条件 `1档` |
| 低档/高档噪声 | 仅 1 条（normalize 后噪声 1 条） | 3 条并存：1档26.6 / 低档26 / 高档55 |
| 原始单位 | 仅归一 unit（dB/W） | unit=dB/W，另保留 raw_unit（分贝/瓦）；保留 test_conditions/source/source_url/evidence_quote/extract_method/version |
| LLM 与规则冲突（功率 45W vs 50W） | 旧逻辑 LLM 覆盖/丢弃规则 | 两条候选均入库、conflict_flag=True、verify_status=conflict、version 记录，待人工核验 |

## 2. 结构化事实核验（validate_article）

用例：知识库已核验 `功率 15W、售价 199 元、一档噪声 26.6dB（测试条件 1档）`；用户问题 `预算 200 元以内风扇推荐`；文章 `美的AB12噪声15dB，售价200元。`
| 项目 | 修改前 | 修改后 |
|---|---|---|
| 核验结果 | `warnings: []`（错误放行） | `passed: False`；errors 2 条：无法核验 `15dB`（同单位已核验值 15W/…不符）、无法核验 `200元`（已核验售价 199 元；问题预算数字不作商品事实） |
| 安全声明 `功率15W` | 仅比数字是否存在 | 绑定已核验参数 param_id + model + 参数名 + 值 + 单位 + 条件 + source + evidence_quote |
| 测试条件 | 不校验 | `高档噪声26.6dB`（事实为 1档）→ 阻断；`一档噪声26.6dB` 通过 |
| 功能宣称 | 只查是否在知识库文本出现 | 按已核验事实判定：KB「遥控=不支持」时文章「支持遥控」→ 阻断；未核验功能宣称 → 阻断 |
| facts_used | 数字存在即算通过 | 逐条绑定已核验参数与证据，否则阻断 |

## 3. 封面价格处理（cover_maker）

| 输入 price | 修改前 | 修改后 |
|---|---|---|
| `199-299元` | `199299` | `199-299` |
| `面议` | `0` | `面议`（不显示 ¥） |
| `199元` | `199` | `199` |

## 4. AI 推荐分析（ai_analyzer）

目标商品 `美的 AB12`，回答 `不推荐美的CD34。`
| 项目 | 修改前 | 修改后 |
|---|---|---|
| our_mentioned / 型号提及 | `True`（仅因同品牌「美的」命中） | 品牌提及=True，型号提及=False，正向推荐=False，首位推荐=False，负面=False → 只计品牌提及 |
| 分项指标 | 仅有 brands / our_mentioned | 新增 品牌/型号提及、正向/负面/首位推荐、官方引用、我方内容引用、参数准确率（含参数陈述正确/总数） |
| 引用来源 | LLM 输出中未匹配的 citation 会追加进列表 | 仅保留录入的真实引用，LLM 自造链接丢弃并计数（`llm_citations_dropped`） |

## 5. 平台推荐（recommend_platforms）

| 场景 | 修改前 | 修改后 |
|---|---|---|
| `persona=student` 冷启动 | 首选 `xiaohongshu`（100，已停用仍首选） | 首选 `zhihu`（92）；`xiaohongshu` disabled=True 置底、recommended=False |
| `persona=value_buyer` 冷启动 | 首选 `smzdm`（100） | 首选 `smzdm`（100，冷启动保持原规则，变化分=8 间隔不变） |
| 有历史信号（知乎被 AI 引用 5 次） | 固定顺序，仍 smzdm | `zhihu` 100+20=112 超 `smzdm`，首选 `zhihu`；reason 显示「AI 引用来源 5 次」 |

## 6. 自动化回归测试

命令：`python -m pytest tests -q` → **44 passed**（含并发 claim 测试重复 3 次稳定通过）
- `tests/test_collect_quality.py`（8）：一.1~一.6 + LLM 冲突落库集成
- `tests/test_knowledge_base.py`（6）：二.1~二.6
- `tests/test_fact_check.py`（10）：三 + 反例/单位/条件/功能/evidence
- `tests/test_article_publish.py`（6）：四.1~四.8 + 并发
- `tests/test_ai_analyzer.py`（6）：五（含示例反例、LLM 引用丢弃）
- `tests/test_strategy_platform.py`（4）：六、七
- `tests/test_effect_monitor.py`（3）：八（同问题集对比/筛选/收录监测）
- `tests/test_migration.py`（1）：九（旧库加列/回填/幂等/唯一索引）
