# -*- coding: utf-8 -*-
"""GEO 内容生产主 Agent（ContentOrchestrator）。

职责：**只做编排**——按序调度 7 个子 Agent、记录每步子 Agent 自主选择的技能、
汇总产物写入文章元数据，并把文章提交到「待人工审核」队列（不替人做审核结论）。
"""
import json
import os
import time
from datetime import datetime, timezone

from ..db import SessionLocal
from ..models import CollectionJob, ContentArticle, Product
from . import content_writer, geo_strategy, question_miner, skills, subagents

ORCHESTRATOR = skills.ORCHESTRATOR

PIPELINE = [
    "persona_analyst",
    "platform_strategist",
    "question_curator",
    "content_writer",
    "fact_checker",
    "compliance_advisor",
    "review_dispatcher",
]

SUBAGENT_FUNCS = {
    "persona_analyst": subagents.run_persona_agent,
    "platform_strategist": subagents.run_platform_agent,
    "question_curator": subagents.run_question_agent,
    "content_writer": subagents.run_writing_agent,
    "fact_checker": subagents.run_fact_check_agent,
    "compliance_advisor": subagents.run_compliance_agent,
    "review_dispatcher": subagents.run_review_dispatcher_agent,
}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(dt: datetime) -> str:
    return dt.isoformat() if dt else ""


def _log(db, job, msg: str):
    job.log = (job.log or "") + f"[{_now().strftime('%H:%M:%S')}] {msg}\n"
    db.commit()


def run_content_job(job_id: int):
    db = SessionLocal()
    job = db.get(CollectionJob, job_id)
    if not job:
        db.close()
        return
    started = time.time()
    try:
        job.status = "running"
        db.commit()
        try:
            options = json.loads(job.input_value or "{}")
        except Exception:
            options = {}

        product = db.get(Product, job.product_id) if job.product_id else None
        if not product:
            raise RuntimeError("商品不存在，无法生成内容")
        verified_nonbasic = [x for x in product.params
                            if bool(getattr(x, "verified", False))
                            and str(getattr(x, "verify_status", "") or "") != "conflict"
                            and (x.category or "") != "基础信息"]
        if not verified_nonbasic:
            raise RuntimeError("商品知识库没有已核验的非基础参数：正式内容生成只能使用已核验事实，请先核验参数后再生成")

        _log(db, job, f"[主Agent] 启动编排：「{ORCHESTRATOR['name']}」v{ORCHESTRATOR['version']} —— {ORCHESTRATOR['role']}")
        chain = " → ".join(skills.AGENT_MAP[a]["name"] for a in PIPELINE)
        _log(db, job, f"[主Agent] 执行链路：{chain} → 人工审核（每一步由子Agent自主检索技能库选技能）")

        # v0.7：GEO 策略上下文（AI 推荐竞品/引用/缺口/历史效果）+ 平台信号 + 资料补充任务
        options = dict(options or {})
        strategy = geo_strategy.build_content_strategy(
            db, product.id, persona=(options.get("persona") or "general"),
            custom_persona=(options.get("custom_persona") or ""),
        )
        new_gaps = geo_strategy.sync_gap_tasks(db, product.id)
        signals = geo_strategy.platform_signals(db, product.id)
        if strategy.get("competitors"):
            top_c = "、".join(str(x.get("name") or "") for x in strategy["competitors"][:3])
            _log(db, job, f"[主Agent] 策略上下文：AI 当前推荐竞品 {len(strategy['competitors'])} 个（{top_c}）；"
                          f"引用来源 {len(strategy.get('citations') or [])} 个；公开信息缺口 {len(strategy.get('missing_info') or [])} 条")
        else:
            _log(db, job, "[主Agent] 策略上下文：暂无 AI 推荐分析数据（冷启动：仅使用已核验知识库 + 用户问题）")
        if new_gaps:
            _log(db, job, f"[主Agent] 已生成 {len(new_gaps)} 条资料补充任务（缺失证据的卖点禁止编造，只能补资料或提醒咨询客服）")

        ctx = {
            "db": db, "job": job, "product": product, "options": options,
            "strategy": strategy, "platform_signals": signals,
            "log": lambda msg: _log(db, job, msg),
        }

        steps = []
        total = len(PIPELINE)
        for order, agent_id in enumerate(PIPELINE, 1):
            agent = skills.AGENT_MAP[agent_id]
            _log(db, job, f"[主Agent] 第 {order}/{total} 步 → 调度「{agent['name']}」：{agent['role']}")
            t0 = time.time()
            res = SUBAGENT_FUNCS[agent_id](ctx)
            dt = int((time.time() - t0) * 1000)
            sk = res["skill"]
            steps.append({
                "order": order,
                "agent": {"id": agent["id"], "name": agent["name"], "role": agent["role"]},
                "skill": {
                    "id": sk["id"], "name": sk["name"], "version": sk.get("version", "1.0"),
                    "score": sk.get("score", 0), "matched": sk.get("matched", []),
                    "reason": sk.get("reason", ""),
                },
                "summary": res.get("summary", ""),
                "duration_ms": dt, "status": "success",
            })
            _log(db, job, f"[主Agent] ✓ 第 {order}/{total} 步完成（{dt}ms）：{res.get('summary', '')}")

        raw = ctx["raw"]
        persona = ctx["persona"]
        platform = ctx["platform"]
        selected = ctx["questions"]
        check = ctx["check"]
        compliance = ctx["compliance"]
        ticket = ctx.get("review_ticket") or {}
        dim = ctx.get("intent_dimension") or question_miner.dominant_dimension(selected)
        now = _now()
        total_ms = int((time.time() - started) * 1000)

        meta = {
            "options": {
                "persona": options.get("persona", "general"),
                "custom_persona": options.get("custom_persona", ""),
                "platform": options.get("platform", ""),
                "question_ids": [q.id for q in selected],
                "extra": (options.get("extra") or "").strip(),
            },
            "persona_reason": f"{persona['label']}：{persona['desc']}",
            "platform_reason": ctx["platform_reason"],
            "platform_auto": ctx["platform_auto"],
            "intent_dimension": dim,
            "intent_dimension_label": question_miner.DIMENSION_LABELS.get(dim, dim),
            "content_form": question_miner.DIMENSION_CONTENT_FORMS.get(dim, ""),
            "channel_suggestion": question_miner.DIMENSION_CHANNELS.get(dim, ""),
            "target_questions": [{"id": q.id, "intent": q.intent, "dimension": question_miner.effective_dimension(q),
                                  "question": q.question} for q in selected],
            "covered_question_ids": check["covered_question_ids"],
            "facts_used": check["facts_used"],
            "warnings": check["warnings"],
            "errors": check.get("errors") or [],
            "notes": check["notes"],
            "fact_check_passed": bool(check.get("passed")),
            "verified_claims": check.get("verified_claims") or [],
            "unverified_claims": check.get("unverified_claims") or [],
            "compliance": compliance,
            "content_strategy": strategy,
            "cover_text": raw.get("cover_text", ""),
            "self_check": raw.get("self_check", ""),
            "model": (os.getenv("LLM_MODEL") or "") if ctx["source"] == "llm" else "rule",
            "prompt_version": content_writer.WRITE_PROMPT_VERSION,
            "data_gap_task_ids": [g["id"] for g in new_gaps],
            "orchestration": {
                "orchestrator": ORCHESTRATOR,
                "steps": steps,
                "subagent_count": len(steps),
                "total_ms": total_ms,
                "human_review_required": True,
            },
            "review_ticket": ticket,
            "human_review": {"status": "pending_review", "submitted_at": _iso(now)},
        }

        article = ContentArticle(
            product_id=product.id, persona=persona["key"], persona_label=persona["label"],
            platform=platform["key"], platform_label=platform["name"],
            title=raw["title"], body=raw["body"],
            tags_json=json.dumps(raw.get("tags") or [], ensure_ascii=False),
            summary=raw.get("summary", ""),
            meta_json=json.dumps(meta, ensure_ascii=False),
            word_count=content_writer._count_words(raw["body"]),
            source=ctx["source"], status="pending_review",
            version=1, approved_version=None,
            fact_check_json=json.dumps(check, ensure_ascii=False),
            compliance_json=json.dumps(compliance, ensure_ascii=False),
        )
        db.add(article)
        db.commit()
        db.refresh(article)

        _log(db, job, f"[主Agent] 文章 #{article.id}《{article.title}》已入库 → 状态：待人工审核（pending_review）")
        _log(db, job, f"[主Agent] 审核单已提交人工审核队列（文章 v1）：事实核验{'通过' if check.get('passed') else '未通过（阻断发布）'} · "
                      f"无法核验事实 {len(check.get('errors') or [])} 条 · 已绑定证据声明 {len(check.get('verified_claims') or [])} 条 · "
                      f"换算提醒 {len(check['notes'])} 条 · 合规关注 {len(compliance['issues'])} 项 —— 等待人工审核员「通过 / 驳回」")

        job = db.get(CollectionJob, job_id)
        job.status = "success"
        job.finished_at = _now()
        step_sec = sum(s["duration_ms"] for s in steps) / 1000
        _log(db, job, f"[主Agent] 编排结束：{total} 个子Agent 全部完成（步骤耗时合计 {step_sec:.1f}s）｜"
                      f"正文 {article.word_count} 字｜覆盖问题 {len(check['covered_question_ids'])}/{len(selected)}")
    except Exception as e:
        db.rollback()
        job = db.get(CollectionJob, job_id)
        if job:
            job.status = "failed"
            job.finished_at = _now()
            job.log = (job.log or "") + f"[{_now().strftime('%H:%M:%S')}] [主Agent] 编排失败：{e}\n"
            db.commit()
    finally:
        db.close()
