# -*- coding: utf-8 -*-
"""GEO 内容生产：7 个子 Agent 实现。

每个子 Agent 开工前都调用 `skills.select_skill()` 在技能库里检索并选用最合适的 skill，
日志里会记录「命中技能 / 匹配度 / 命中依据」；主 Agent（orchestrator）只负责调度。
"""
import os

from ..models import UserQuestion
from ..templates import PERSONA_MAP, PERSONAS, PLATFORM_MAP
from . import content_writer as cw
from . import llm, question_miner, skills


def _log(ctx, msg: str):
    ctx["log"](msg)


def _pick(ctx, agent_id: str, query: str) -> dict:
    """子Agent 检索技能库并记录选用的 skill。"""
    sk = skills.select_skill(agent_id, query)
    agent = skills.AGENT_MAP[agent_id]
    _log(ctx, f"  ↳ {agent['name']} 检索技能库 → 命中「{sk['name']}」v{sk['version']}"
              f"（匹配度 {sk['score']:.2f}｜{sk['reason']}）")
    return sk


# ---------------------------------------------------------------- 1) 人群洞察

def run_persona_agent(ctx: dict) -> dict:
    options = ctx["options"]
    pkey = (options.get("persona") or "general").strip()
    custom = (options.get("custom_persona") or "").strip()
    if pkey == "custom":
        query = f"自定义人群语义归类 自定义人群描述 {custom}"
    else:
        base = PERSONA_MAP.get(pkey) or PERSONA_MAP["general"]
        query = f"预设人群画像解析 预设人群 画像解析 {base['name']} {base['key']} {base['desc']}"
    skill = _pick(ctx, "persona_analyst", query)
    parsed = cw._resolve_persona(options)
    ctx["persona"] = parsed
    desc = parsed["desc"][:60] + ("…" if len(parsed["desc"]) > 60 else "")
    return {"skill": skill, "summary": f"人群「{parsed['label']}」：{desc}｜最关心：{parsed['care']}"}


def _peek_questions(db, product, options: dict) -> list:
    """与问题策划子Agent 相同的选择规则（用于平台策略提前感知意图维度，不写日志）。"""
    all_qs = db.query(UserQuestion).filter(UserQuestion.product_id == product.id).all()
    qids = options.get("question_ids") or []
    if qids:
        want = []
        for x in qids:
            try:
                want.append(int(x))
            except Exception:
                pass
        by_id = {q.id: q for q in all_qs}
        selected = [by_id[i] for i in want if i in by_id]
        if selected:
            return selected
        return sorted(all_qs, key=lambda q: (-(q.priority or 0), q.id or 0))[:5]
    keys = sorted([q for q in all_qs if q.is_key], key=lambda q: (-(q.priority or 0), q.id or 0))
    if keys:
        return keys
    return sorted(all_qs, key=lambda q: (-(q.priority or 0), q.id or 0))[:5]


# ---------------------------------------------------------------- 2) 平台策略

def run_platform_agent(ctx: dict) -> dict:
    options = ctx["options"]
    persona = ctx["persona"]
    req = (options.get("platform") or "").strip()
    if req and req in PLATFORM_MAP:
        pl = PLATFORM_MAP[req]
        query = f"手动指定平台适配校验 手动 指定平台 {pl['name']} {pl['key']} 覆盖 切换"
    else:
        query = f"未指定平台 自动匹配 人群平台顺位 默认推荐 首选主阵地 {persona['label']} {persona['care']}"
    skill = _pick(ctx, "platform_strategist", query)

    custom = options.get("custom_persona", "") if persona["key"] == "custom" else ""
    peek = _peek_questions(ctx["db"], ctx["product"], options)
    dim = question_miner.dominant_dimension(peek)
    ctx["intent_dimension"] = dim
    rec = cw.recommend_platforms(
        "custom" if persona["key"] == "custom" else persona["key"], custom_text=custom,
        signals=ctx.get("platform_signals"), dimension=dim,
    )
    top = rec["top"]
    if req and req in PLATFORM_MAP:
        platform = PLATFORM_MAP[req]
        auto = False
        same = top and top["key"] == req
        extra = "（与 Agent 首选一致）" if same else f"（Agent 首选建议：{top['name']}，已按指定平台生成）"
        reason = f"手动指定平台{extra}"
        summary = f"平台「{platform['name']}」（手动指定；Agent 首选 {top['name'] if top else '-'}）"
    else:
        platform = PLATFORM_MAP[top["key"]]
        auto = True
        reason = top["reason"]
        summary = f"平台「{platform['name']}」（按人群顺位自动匹配主阵地）"
    ctx["platform"] = platform
    ctx["platform_auto"] = auto
    ctx["platform_reason"] = reason
    dim_txt = (f"｜意图维度：{question_miner.DIMENSION_LABELS.get(dim, dim)}"
               f"（建议渠道：{question_miner.DIMENSION_CHANNELS.get(dim, '')}）") if dim else ""
    return {"skill": skill, "summary": summary + dim_txt}


# ---------------------------------------------------------------- 3) 问题策划

def run_question_agent(ctx: dict) -> dict:
    db = ctx["db"]
    product = ctx["product"]
    qids = ctx["options"].get("question_ids") or []
    all_qs = db.query(UserQuestion).filter(UserQuestion.product_id == product.id).all()

    if qids:
        skill = _pick(ctx, "question_curator", "自选问题子集 勾选 指定问题 子集 自定义问题")
    else:
        skill = _pick(ctx, "question_curator", "默认 重点问题优先 重点问题 重点 优先 key")

    selected = []
    if qids:
        want = []
        for x in qids:
            try:
                want.append(int(x))
            except Exception:
                pass
        by_id = {q.id: q for q in all_qs}
        selected = [by_id[i] for i in want if i in by_id]
    else:
        selected = sorted([q for q in all_qs if q.is_key], key=lambda q: (-(q.priority or 0), q.id or 0))
        if not selected:
            _log(ctx, "  ↳ 重点问题为空 → 问题策划子Agent 重新检索技能库切换兜底技能")
            skill = _pick(ctx, "question_curator", "无重点问题 按热度补齐 兜底 热度")

    if not selected:
        _log(ctx, "  ↳ 所选问题为空/无效 → 问题策划子Agent 重新检索技能库切换兜底技能")
        skill = _pick(ctx, "question_curator", "无重点问题 按热度补齐 兜底 热度")
        selected = sorted(all_qs, key=lambda q: (-(q.priority or 0), q.id or 0))[:5]

    if not selected:
        raise RuntimeError("该商品还没有用户问题，请先在商品详情页「AI 挖掘问题」或手动添加问题，再生成文章")

    ctx["questions"] = selected
    ctx["intent_dimension"] = question_miner.dominant_dimension(selected)
    names = " / ".join(q.question[:20] for q in selected[:3]) + ("…" if len(selected) > 3 else "")
    return {"skill": skill, "summary": f"纳入 {len(selected)} 个用户问题：{names}"}


# ---------------------------------------------------------------- 4) 内容写作

def run_writing_agent(ctx: dict) -> dict:
    product = ctx["product"]
    persona = ctx["persona"]
    platform = ctx["platform"]
    questions = ctx["questions"]
    extra = (ctx["options"].get("extra") or "").strip()
    llm_ok = llm.llm_configured()
    dim = ctx.get("intent_dimension") or question_miner.dominant_dimension(questions)
    dim_label = question_miner.DIMENSION_LABELS.get(dim, dim)

    query = (f"平台写作 生成文章 {platform['name']} {platform['key']} "
             f"{platform['style'][:40]} {platform['length']} 人群 {persona['label']}")
    if not llm_ok:
        query += " 规则模板兜底 规则 无模型 rule 回退"
    skill = _pick(ctx, "content_writer", query)

    base_persona = PERSONA_MAP.get(persona.get("base_key") or "general", PERSONAS[0])
    source = "llm"
    if skill["id"] == "writing_rule_fallback" or not llm_ok:
        if not llm_ok:
            _log(ctx, "  未配置 LLM_API_KEY → 按「规则模板兜底写作」生成（仅复述知识库参数）")
        raw = cw.rule_write(product, base_persona, platform, questions, dimension=dim)
        source = "rule"
    else:
        model = os.getenv("LLM_MODEL") or "deepseek-chat"
        block = cw._norm_persona_block(persona["label"], persona["desc"], persona["traits"], persona["care"])
        _log(ctx, f"  调用 LLM（{model}）按技能「{skill['name']}」写作，目标篇幅 {platform['length']}…")
        try:
            raw = cw.llm_write(product, block, platform, questions, extra, strategy=ctx.get("strategy"), dimension=dim)
            _log(ctx, f"  LLM 返回文章《{raw['title']}》，正文 {cw._count_words(raw['body'])} 字")
            if raw.get("replaced_internal"):
                _log(ctx, "  已将正文中的内部用语「知识库」自动替换为「官方资料」")
        except Exception as e:
            _log(ctx, f"  LLM 写作失败 → 内容写作子Agent 重新检索技能库切换兜底：{e}")
            skill = _pick(ctx, "content_writer", "规则模板兜底 规则 无模型 rule 回退")
            raw = cw.rule_write(product, base_persona, platform, questions, dimension=dim)
            source = "rule"

    ctx["raw"] = raw
    ctx["source"] = source
    return {
        "skill": skill,
        "summary": f"文章《{raw['title']}》{cw._count_words(raw['body'])} 字（{'LLM 生成' if source == 'llm' else '规则模板兜底'}｜{dim_label}）",
    }


# ---------------------------------------------------------------- 5) 事实核对

def run_fact_check_agent(ctx: dict) -> dict:
    skill = _pick(ctx, "fact_checker",
                  "全量事实核对 数字 参数 单位 编造 宣称 功能 亲历 体验 证言 链接 内部术语 事实清单 核对")
    check = cw.validate_article(ctx["product"], ctx["raw"], ctx["questions"])
    ctx["check"] = check
    warnings, notes = check["warnings"], check["notes"]
    errors = check.get("errors") or []
    if errors:
        _log(ctx, f"  事实核对未通过：{len(errors)} 条无法核验事实（阻断正式发布，需修改后重新审核）")
        for w in errors[:4]:
            _log(ctx, f"    · {w}")
    elif warnings:
        _log(ctx, f"  事实核对：发现 {len(warnings)} 条提醒（非阻断）")
        for w in warnings[:4]:
            _log(ctx, f"    · {w}")
    else:
        _log(ctx, "  事实核对通过：全部数字/功能声明均可绑定已核验知识库证据")
    if notes:
        _log(ctx, f"  另有 {len(notes)} 条换算/计算类提醒（电费、单位换算等，供人工复核）")
    return {
        "skill": skill,
        "summary": (f"事实核验{'通过' if check.get('passed') else '未通过'} · 无法核验事实 {len(check.get('errors') or [])} 条 · "
                    f"已绑定证据声明 {len(check.get('verified_claims') or [])} 条 · 换算提醒 {len(notes)} 条"),
    }


# ---------------------------------------------------------------- 6) 合规审核与 GEO 覆盖

AD_LAW_PHRASES = [
    "最好", "最强", "最佳", "最优", "最便宜", "最低价", "最静音", "最省电", "最耐用", "最安全",
    "第一品牌", "销量第一", "全网第一", "排名第一", "行业第一", "绝对", "顶级", "唯一", "国家级",
    "100%", "百分百", "史上最强", "全网最低", "王牌", "至尊", "永久", "零风险",
]
PLATFORM_RISK_PHRASES = [
    "加微信", "加V", "加v", "扫码", "私信我", "私聊", "站外链接", "点击链接", "评论区链接",
    "内部券", "返现", "限时秒杀", "限时抢购", "代购", "刷单", "好评返现",
]


def compliance_scan(ctx: dict) -> dict:
    """合规与 GEO 覆盖检查（复用 content_writer.compliance_scan，供生成与改稿重检共用）。"""
    return cw.compliance_scan(ctx["product"], ctx["raw"], ctx["check"], ctx["questions"])


def run_compliance_agent(ctx: dict) -> dict:
    skill = _pick(ctx, "compliance_advisor",
                  "合规全检 广告法 极限词 绝对化 平台引流 敏感词 GEO 覆盖 关键词 问题覆盖 品牌 型号 核对")
    report = compliance_scan(ctx)
    ctx["compliance"] = report
    if report["issues"]:
        for it in report["issues"][:6]:
            _log(ctx, f"  [{it['level']}] {it['item']}：{it['detail'][:72]}")
    else:
        _log(ctx, "  合规与 GEO 覆盖检查通过：无极限词/引流敏感词，品牌型号与目标问题覆盖达标")
    g = report["geo"]
    return {
        "skill": skill,
        "summary": f"合规/GEO 检查 {len(report['issues'])} 项需关注 · 问题覆盖 {g['covered']}/{g['targets']}（{g['coverage_pct']}%）",
    }


# ---------------------------------------------------------------- 7) 人工审核调度

def run_review_dispatcher_agent(ctx: dict) -> dict:
    skill = _pick(ctx, "review_dispatcher", "人工审核 审核单 提交审核 审核队列 人工 队列")
    check, comp = ctx["check"], ctx["compliance"]
    ticket = {
        "checklist": [
            "逐条核对「编造风险提醒」：修改或确认后放行",
            "复核「换算 / 计算类提醒」（电费、单位换算等假设是否合理）",
            "确认合规检查结果（广告法极限词 / 平台引流敏感词 / GEO 覆盖）",
            "确认标题、摘要与平台语态适配，再点「审核通过」或「驳回」",
        ],
        "fact_warnings": len(check["warnings"]),
        "fact_notes": len(check["notes"]),
        "compliance_issues": len(comp["issues"]),
        "covered": len(check["covered_question_ids"]),
        "targets": len(ctx["questions"]),
    }
    ctx["review_ticket"] = ticket
    return {
        "skill": skill,
        "summary": (f"审核单已生成：编造风险 {ticket['fact_warnings']} 条 · 换算提醒 {ticket['fact_notes']} 条 · "
                    f"合规关注 {ticket['compliance_issues']} 项 → 提交「待人工审核」队列"),
    }
