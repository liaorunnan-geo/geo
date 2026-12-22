# -*- coding: utf-8 -*-
"""GEO 内容生产：子 Agent 花名册 + 技能库（Skill Registry）+ 技能检索器。

架构约定：
- 每一步由独立的**子 Agent**负责；子 Agent 开工前先用任务上下文在技能库中检索、选择最合适的 skill，
  并把「命中技能 / 匹配度 / 命中依据」写进日志与编排记录。
- 主 Agent（`orchestrator.ContentOrchestrator`）只做调度编排、日志汇总与提交人工审核，不直接执行子任务。
"""

ORCHESTRATOR = {
    "id": "content_orchestrator",
    "name": "GEO 内容生产主 Agent",
    "version": "1.0",
    "role": "编排 7 个子 Agent 按序执行，记录每步子 Agent 的技能选择，汇总产物并提交人工审核",
}

# ---------------------------------------------------------------- 技能库

SKILLS = [
    # 1) 人群洞察子Agent
    {
        "id": "persona_preset_profile", "name": "预设人群画像解析", "version": "1.0",
        "stage": "persona", "agent": "persona_analyst",
        "description": "读取预设人群画像（特征 / 核心关切 / 平台倾向），产出内容写作的人群策略",
        "keywords": ["预设", "画像", "预设人群", "画像解析", "学生党", "年轻白领", "宝妈", "中老年", "性价比", "大众家庭"],
    },
    {
        "id": "persona_custom_classify", "name": "自定义人群语义归类", "version": "1.0",
        "stage": "persona", "agent": "persona_analyst",
        "description": "把自定义人群描述按关键词归类到最接近的画像，并提炼读者画像",
        "keywords": ["自定义", "自定义人群", "描述", "归类", "子女", "爸妈", "父母", "退休", "帮我"],
    },
    # 2) 平台策略子Agent
    {
        "id": "platform_auto_match", "name": "人群平台顺位自动匹配", "version": "1.0",
        "stage": "platform", "agent": "platform_strategist",
        "description": "平台未指定时，按目标人群的平台顺位自动选主阵地并给出匹配理由",
        "keywords": ["未指定", "自动匹配", "自动", "默认", "主阵地", "人群平台顺位", "首选", "推荐平台"],
    },
    {
        "id": "platform_manual_adapt", "name": "指定平台适配校验", "version": "1.0",
        "stage": "platform", "agent": "platform_strategist",
        "description": "用户手动指定平台时校验适配度，记录与 Agent 建议平台的差异",
        "keywords": ["手动指定", "手动", "指定平台", "覆盖", "切换", "适配校验",
                     "小红书", "知乎", "今日头条", "抖音", "什么值得买", "B站", "公众号",
                     "xiaohongshu", "zhihu", "toutiao", "douyin", "smzdm", "bilibili", "wechat"],
    },
    # 3) 问题策划子Agent
    {
        "id": "question_key_priority", "name": "重点问题优先策略", "version": "1.0",
        "stage": "questions", "agent": "question_curator",
        "description": "默认勾选模块二问题库里的 ★ 重点问题（按热度优先），让文章优先回应高价值问题",
        "keywords": ["默认", "重点问题", "重点", "优先", "key"],
    },
    {
        "id": "question_custom_subset", "name": "自选问题子集策略", "version": "1.0",
        "stage": "questions", "agent": "question_curator",
        "description": "只使用用户勾选的问题子集，并校验问题是否属于当前商品",
        "keywords": ["自选", "勾选", "指定问题", "子集", "自定义问题"],
    },
    {
        "id": "question_hot_fallback", "name": "无重点按热度补齐", "version": "1.0",
        "stage": "questions", "agent": "question_curator",
        "description": "重点问题为空或所选问题无效时，按热度优先取前 5 个问题兜底",
        "keywords": ["无重点", "补齐", "兜底", "热度", "回退"],
    },
    # 4) 内容写作子Agent：7 个平台风格技能 + 规则兜底
    {
        "id": "writing_xiaohongshu_seed", "name": "小红书种草/避坑体写作", "version": "1.0",
        "stage": "writing", "agent": "content_writer",
        "description": "口语化种草/避坑，短句分段、适度 emoji、第二人称场景代入、话题标签 5~8 个",
        "keywords": ["小红书", "xiaohongshu", "种草", "避坑", "emoji", "话题标签"],
    },
    {
        "id": "writing_zhihu_review", "name": "知乎理性测评体写作", "version": "1.0",
        "stage": "writing", "agent": "content_writer",
        "description": "结论先行、逐项解读参数、适合/不适合人群、选购标准，理性专业",
        "keywords": ["知乎", "zhihu", "理性", "测评", "结论先行", "参数解读", "深度解析"],
    },
    {
        "id": "writing_toutiao_plain", "name": "今日头条大白话写作", "version": "1.0",
        "stage": "writing", "agent": "content_writer",
        "description": "通俗易懂、生活化叙事、短句短段、少术语少 emoji，照顾中老年读者",
        "keywords": ["今日头条", "toutiao", "头条", "大白话", "通俗", "中老年"],
    },
    {
        "id": "writing_douyin_script", "name": "抖音口播分镜脚本", "version": "1.0",
        "stage": "writing", "agent": "content_writer",
        "description": "45~60 秒短视频脚本：黄金 3 秒钩子 + 分镜（画面/口播/字幕）+ 结尾引导",
        "keywords": ["抖音", "douyin", "口播", "分镜", "短视频", "脚本"],
    },
    {
        "id": "writing_smzdm_guide", "name": "什么值得买导购文写作", "version": "1.0",
        "stage": "writing", "agent": "content_writer",
        "description": "参数速览 + 优缺点 + 注意事项 + 适合人群与入手建议，理性比价",
        "keywords": ["什么值得买", "smzdm", "值得买", "导购", "比价", "参数速览"],
    },
    {
        "id": "writing_bilibili_script", "name": "B站视频脚本写作", "version": "1.0",
        "stage": "writing", "agent": "content_writer",
        "description": "分章节视频脚本：开场结论 + 章节（画面+口播）+ 总结，适合弹幕互动",
        "keywords": ["B站", "bilibili", "视频脚本", "弹幕", "分章节"],
    },
    {
        "id": "writing_wechat_longform", "name": "微信公众号深度长文", "version": "1.0",
        "stage": "writing", "agent": "content_writer",
        "description": "生活场景 + 结构化小标题的深度图文，适合转发给家人",
        "keywords": ["公众号", "wechat", "微信", "深度图文", "长文", "转发"],
    },
    {
        "id": "writing_rule_fallback", "name": "规则模板兜底写作", "version": "1.0",
        "stage": "writing", "agent": "content_writer",
        "description": "未配置 LLM 或 LLM 失败时，用规则模板复述知识库参数生成文章",
        "keywords": ["规则模板", "兜底", "规则", "无模型", "无LLM", "rule", "回退"],
    },
    # 5) 事实核对子Agent
    {
        "id": "fact_check_full_audit", "name": "全量事实核对", "version": "1.0",
        "stage": "fact_check", "agent": "fact_checker",
        "description": "对照知识库核对数字参数、功能宣称、亲历体验、内部术语、链接与事实清单",
        "keywords": ["全量", "事实核对", "事实", "核对", "数字", "参数", "编造", "宣称",
                     "亲历", "体验", "证言", "链接", "术语", "事实清单"],
    },
    {
        "id": "fact_check_numeric_focus", "name": "数字参数专项核对", "version": "1.0",
        "stage": "fact_check", "agent": "fact_checker",
        "description": "专项比对正文数字与知识库数值（含单位换算、电价推导）",
        "keywords": ["数字", "单位", "换算", "数值", "比对"],
    },
    {
        "id": "fact_check_voice_focus", "name": "宣称与体验专项核对", "version": "1.0",
        "stage": "fact_check", "agent": "fact_checker",
        "description": "专项检查功能/资质宣称、亲历体验与证言式表述",
        "keywords": ["宣称", "体验", "亲历", "证言", "功能", "极限"],
    },
    # 6) 合规审核子Agent
    {
        "id": "compliance_full_audit", "name": "合规与 GEO 覆盖全检", "version": "1.0",
        "stage": "compliance", "agent": "compliance_advisor",
        "description": "广告法极限词扫描 + 平台引流敏感词扫描 + GEO 关键问题/品牌型号覆盖评估",
        "keywords": ["合规", "广告法", "极限词", "绝对化", "平台引流", "引流", "敏感词",
                     "GEO", "覆盖", "关键词", "问题覆盖", "核对"],
    },
    {
        "id": "compliance_ad_law_scan", "name": "广告法极限词扫描", "version": "1.0",
        "stage": "compliance", "agent": "compliance_advisor",
        "description": "扫描「最好 / 第一 / 顶级 / 绝对 / 全网最低」等绝对化违禁表述",
        "keywords": ["广告法", "极限词", "绝对化", "最好", "第一", "顶级"],
    },
    {
        "id": "compliance_platform_ban_scan", "name": "平台引流敏感词扫描", "version": "1.0",
        "stage": "compliance", "agent": "compliance_advisor",
        "description": "扫描站外引流、私信、微信、内部券、返现、限时秒杀等平台风险词",
        "keywords": ["平台引流", "引流", "敏感词", "私信", "微信", "站外", "禁词"],
    },
    {
        "id": "compliance_geo_coverage", "name": "GEO 覆盖度评估", "version": "1.0",
        "stage": "compliance", "agent": "compliance_advisor",
        "description": "评估品牌/型号是否出现、目标用户问题覆盖比例、引用知识库参数数量",
        "keywords": ["GEO", "覆盖", "关键词", "问题", "品牌", "型号"],
    },
    # 7) 人工审核调度子Agent
    {
        "id": "review_queue_dispatch", "name": "人工审核队列提交", "version": "1.0",
        "stage": "human_review", "agent": "review_dispatcher",
        "description": "生成人工审核单（附事实核对 + 合规报告），把文章推入待人工审核队列，等待审核员通过或驳回",
        "keywords": ["人工审核", "审核单", "审核队列", "提交审核", "人工", "队列"],
    },
]

SKILL_MAP = {s["id"]: s for s in SKILLS}

# ---------------------------------------------------------------- 子Agent花名册

AGENTS = [
    {
        "id": "persona_analyst", "name": "人群洞察子Agent", "stage": "persona",
        "role": "解析目标人群画像、特征与核心关切",
        "candidates": ["persona_preset_profile", "persona_custom_classify"],
    },
    {
        "id": "platform_strategist", "name": "平台策略子Agent", "stage": "platform",
        "role": "为人群选择适配平台并给出匹配理由（自动匹配 / 手动覆盖校验）",
        "candidates": ["platform_auto_match", "platform_manual_adapt"],
    },
    {
        "id": "question_curator", "name": "问题策划子Agent", "stage": "questions",
        "role": "从用户问题库挑选文章要回应的消费者问题",
        "candidates": ["question_key_priority", "question_custom_subset", "question_hot_fallback"],
    },
    {
        "id": "content_writer", "name": "内容写作子Agent", "stage": "writing",
        "role": "按所选平台的语态、结构与篇幅生成文章（LLM 或规则兜底）",
        "candidates": [
            "writing_xiaohongshu_seed", "writing_zhihu_review", "writing_toutiao_plain",
            "writing_douyin_script", "writing_smzdm_guide", "writing_bilibili_script",
            "writing_wechat_longform", "writing_rule_fallback",
        ],
    },
    {
        "id": "fact_checker", "name": "事实核对子Agent", "stage": "fact_check",
        "role": "对照商品知识库核对数字参数、功能宣称、亲历体验、内部术语与链接",
        "candidates": ["fact_check_full_audit", "fact_check_numeric_focus", "fact_check_voice_focus"],
    },
    {
        "id": "compliance_advisor", "name": "合规审核子Agent", "stage": "compliance",
        "role": "广告法极限词、平台引流敏感词与 GEO 覆盖检查，生成人工审核要点",
        "candidates": [
            "compliance_full_audit", "compliance_ad_law_scan",
            "compliance_platform_ban_scan", "compliance_geo_coverage",
        ],
    },
    {
        "id": "review_dispatcher", "name": "人工审核调度子Agent", "stage": "human_review",
        "role": "生成人工审核单并把文章提交「待人工审核」队列",
        "candidates": ["review_queue_dispatch"],
    },
]

AGENT_MAP = {a["id"]: a for a in AGENTS}


def _lower(s) -> str:
    return str(s or "").lower()


def select_skill(agent_id: str, task_text: str = "") -> dict:
    """子Agent 在开工前检索技能库：按关键词命中数打分，返回最合适的 skill 与命中依据。"""
    agent = AGENT_MAP.get(agent_id)
    if not agent:
        raise ValueError(f"未知子Agent：{agent_id}")
    cands = [SKILL_MAP[s] for s in agent["candidates"] if s in SKILL_MAP]
    if not cands:
        raise ValueError(f"子Agent「{agent_id}」没有可用技能")

    text = _lower(task_text)
    scored = []
    for sk in cands:
        hits = []
        for kw in sk.get("keywords", []):
            if _lower(kw) in text and kw not in hits:
                hits.append(kw)
        score = min(0.99, 0.30 + 0.12 * len(hits))
        scored.append((round(score, 2), len(hits), sk, hits))

    if len(scored) == 1:
        sk = scored[0][2]
        return {
            "id": sk["id"], "name": sk["name"], "version": sk.get("version", "1.0"),
            "description": sk.get("description", ""),
            "score": 1.0, "matched": [],
            "reason": "该子Agent的唯一技能，直接命中",
        }

    scored.sort(key=lambda x: (-x[0], -x[1]))
    score, _, sk, hits = scored[0]
    reason = ("命中关键词：" + "、".join(hits[:8])) if hits else "无关键词命中，按候选顺序选用默认第一项"
    return {
        "id": sk["id"], "name": sk["name"], "version": sk.get("version", "1.0"),
        "description": sk.get("description", ""),
        "score": score, "matched": hits[:8], "reason": reason,
    }


def rank_skills(agent_id: str, task_text: str = "") -> list:
    """返回某子Agent候选技能的完整评分排序（调试/展示用）。"""
    agent = AGENT_MAP.get(agent_id)
    if not agent:
        raise ValueError(f"未知子Agent：{agent_id}")
    text = _lower(task_text)
    rows = []
    for sid in agent["candidates"]:
        sk = SKILL_MAP[sid]
        hits = [kw for kw in sk.get("keywords", []) if _lower(kw) in text]
        rows.append({"id": sid, "name": sk["name"], "hits": len(hits),
                     "score": min(0.99, round(0.30 + 0.12 * len(hits), 2))})
    rows.sort(key=lambda r: (-r["score"], -r["hits"]))
    return rows


def public_catalog() -> dict:
    """对外展示的技能目录（按子Agent 分组）。"""
    agents = []
    for a in AGENTS:
        agents.append({
            **a,
            "candidate_names": [SKILL_MAP[s]["name"] for s in a["candidates"] if s in SKILL_MAP],
        })
    return {
        "orchestrator": ORCHESTRATOR,
        "agents": agents,
        "skills": [
            {k: s.get(k) for k in ("id", "name", "version", "stage", "agent", "description", "keywords")}
            for s in SKILLS
        ],
    }
