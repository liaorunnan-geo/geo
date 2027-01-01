# -*- coding: utf-8 -*-
"""GEO 内容策略与反馈（v0.7）：打通「AI 推荐分析 ↔ 内容生产 ↔ 平台选择」。

- platform_signals(db, product_id)：汇总 AI 实际引用来源 / 历史内容被引用 / 渠道收录 / 历史发布效果
- build_content_strategy(...)：竞品、竞品被推荐原因、AI 引用网站文章、我方公开信息缺口、历史效果、选题、渠道策略
- sync_gap_tasks(...)：把缺失公开信息 / 冲突参数转成「资料补充任务」，禁止编造卖点
"""
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from ..models import (
    AiAnalysisRun,
    ContentArticle,
    ContentPublication,
    DataGapTask,
    GeoSource,
    IndexMonitorRecord,
    Product,
    UserQuestion,
)
from ..templates import PLATFORM_MAP
from . import content_writer, question_miner

_PLATFORM_DOMAIN_HINTS = [
    ("zhihu", ("zhihu.com", "知乎")),
    ("smzdm", ("smzdm.com", "什么值得买")),
    ("toutiao", ("toutiao.com", "今日头条")),
    ("xiaohongshu", ("xiaohongshu.com", "xhslink.com", "小红书")),
    ("douyin", ("douyin.com", "抖音")),
    ("bilibili", ("bilibili.com", "b23.tv", "B站")),
    ("wechat", ("mp.weixin.qq.com", "weixin.qq.com", "公众号", "微信公众号")),
]


def _j(s, default):
    try:
        return json.loads(s) if s else default
    except Exception:
        return default


def normalize_title(s: str) -> str:
    return re.sub(r"[\s，。；、：:,.;\-—_/（）()\[\]【】\"'“”]+", "", str(s or "")).lower()


def map_platform_from_source(site: str = "", url: str = "", title: str = "") -> str:
    text = f"{site} {url} {title}".lower()
    for key, hints in _PLATFORM_DOMAIN_HINTS:
        for h in hints:
            if h.lower() in text:
                return key
    if site:
        for key, pl in PLATFORM_MAP.items():
            if pl["name"] in site:
                return key
    return ""


def map_channel_to_platform(channel: str) -> str:
    ch = str(channel or "").strip()
    if not ch:
        return ""
    if ch in PLATFORM_MAP:
        return ch
    for key, pl in PLATFORM_MAP.items():
        if ch == pl["name"] or ch.lower() == key.lower():
            return key
    return map_platform_from_source(ch, ch, "")


def _url_match(cit_url: str, pub_url: str) -> bool:
    a, b = (cit_url or "").strip(), (pub_url or "").strip()
    if not a or not b:
        return False
    if a == b:
        return True
    try:
        pa, pb = urlparse(a), urlparse(b)
        if pa.netloc and pb.netloc and pa.netloc.lower() == pb.netloc.lower() and pa.path and pb.path:
            return pa.path.rstrip("/") == pb.path.rstrip("/") or pa.path.startswith(pb.path.rstrip("/") + "/")
    except Exception:
        pass
    return a.startswith(b) or b.startswith(a)


def run_cited_urls(citations: list, pub_urls: list) -> list:
    """返回该回答引用到的我方已发布链接列表。"""
    hits = []
    for c in citations or []:
        u = str((c or {}).get("url") or "").strip()
        if not u:
            continue
        for pu in pub_urls or []:
            if _url_match(u, pu):
                hits.append(pu)
                break
    return hits


def platform_signals(db, product_id: int) -> dict:
    """平台推荐信号：{platform_key: {ai_citations, history_cited, indexed, not_indexed, pending, history_effect_delta}}"""
    signals = {
        key: {"ai_citations": 0, "history_cited": 0, "indexed": 0, "not_indexed": 0,
              "pending": 0, "history_effect_delta": None}
        for key in PLATFORM_MAP
    }
    runs = (db.query(AiAnalysisRun)
            .filter(AiAnalysisRun.product_id == product_id)
            .order_by(AiAnalysisRun.id.desc()).limit(200).all())
    pubs = (db.query(ContentPublication)
            .join(ContentArticle, ContentPublication.article_id == ContentArticle.id)
            .filter(ContentArticle.product_id == product_id).all())
    pub_urls = [(p.platform, p.url) for p in pubs if p.url and p.url.strip()]

    # 1) AI 实际引用来源分布 + 2) 历史内容被引用次数
    for r in runs:
        cits = _j(r.citations_json, [])
        for c in cits:
            pk = map_platform_from_source(str(c.get("site") or ""), str(c.get("url") or ""), str(c.get("title") or ""))
            if pk in signals:
                signals[pk]["ai_citations"] += 1
            for pkey, purl in pub_urls:
                if _url_match(str(c.get("url") or ""), purl) and pkey in signals:
                    signals[pkey]["history_cited"] += 1

    # 3) 渠道收录情况
    for rec in db.query(IndexMonitorRecord).filter(IndexMonitorRecord.product_id == product_id).all():
        pk = map_channel_to_platform(rec.channel)
        if pk not in signals:
            continue
        st = (rec.index_status or "").lower()
        if st == "indexed":
            signals[pk]["indexed"] += 1
        elif st == "not_indexed":
            signals[pk]["not_indexed"] += 1
        elif st == "pending":
            signals[pk]["pending"] += 1

    # 4) 历史发布效果（按平台：该平台发布前基线 vs 发布后复测的目标型号正向推荐率差）
    for key in PLATFORM_MAP:
        pl_pubs = [p for p in pubs if p.platform == key and p.status == "published"]
        if not pl_pubs:
            continue
        times = [p.finished_at or p.updated_at for p in pl_pubs if (p.finished_at or p.updated_at)]
        if not times or not runs:
            continue
        first_t, last_t = min(times), max(times)
        base_n = base_pos = post_n = post_pos = 0
        for r in runs:
            rt = r.created_at or datetime.min
            phase = (r.phase or "").lower()
            is_post = (phase == "post") or (rt >= last_t)
            is_base = (phase == "baseline") or (rt < first_t)
            if is_post:
                post_n += 1
                post_pos += 1 if bool(r.positive_recommendation) else 0
            elif is_base:
                base_n += 1
                base_pos += 1 if bool(r.positive_recommendation) else 0
        if base_n > 0 and post_n > 0:
            signals[key]["history_effect_delta"] = round(post_pos / post_n - base_pos / base_n, 4)
    return signals


def _publication_history(db, product_id: int) -> dict:
    pubs = (db.query(ContentPublication)
            .join(ContentArticle, ContentPublication.article_id == ContentArticle.id)
            .filter(ContentArticle.product_id == product_id).all())
    by_status, by_platform = {}, {}
    for p in pubs:
        by_status[p.status] = by_status.get(p.status, 0) + 1
        if p.status == "published":
            by_platform[p.platform] = by_platform.get(p.platform, 0) + 1
    idx_recs = db.query(IndexMonitorRecord).filter(IndexMonitorRecord.product_id == product_id).all()
    indexed = sum(1 for r in idx_recs if r.index_status == "indexed")
    runs = db.query(AiAnalysisRun).filter(AiAnalysisRun.product_id == product_id).all()
    base = [r for r in runs if (r.phase or "baseline") == "baseline"]
    post = [r for r in runs if (r.phase or "") == "post"]

    def rate(rows, attr):
        return round(sum(1 for r in rows if bool(getattr(r, attr))) / len(rows), 4) if rows else None

    return {
        "published_total": sum(by_platform.values()),
        "published_by_platform": by_platform,
        "publications_by_status": by_status,
        "index_records": len(idx_recs),
        "indexed_records": indexed,
        "baseline_sample": len(base),
        "post_sample": len(post),
        "baseline_model_mention_rate": rate(base, "model_mentioned"),
        "post_model_mention_rate": rate(post, "model_mentioned"),
        "baseline_positive_rate": rate(base, "positive_recommendation"),
        "post_positive_rate": rate(post, "positive_recommendation"),
    }


def _target_model_rec(product, rec: dict) -> bool:
    model = (product.model or "").strip()
    if not model:
        return False
    rm = str(rec.get("model") or "")
    return model.lower() in rm.lower()


def source_structure(db, product_id: int) -> dict:
    """信源库结构（v0.8）：自有/第三方/UGC 计数与缺口（供内容策略/渠道策略参考）。"""
    rows = (db.query(GeoSource).filter(GeoSource.product_id == product_id)
            .order_by(GeoSource.id.desc()).all())
    by_type = {"owned": 0, "third_party": 0, "ugc": 0}
    by_status = {"planned": 0, "contacted": 0, "published": 0, "indexed": 0, "cited": 0}
    for s in rows:
        by_type[s.source_type] = by_type.get(s.source_type, 0) + 1
        by_status[s.status] = by_status.get(s.status, 0) + 1
    gaps = []
    if not by_type.get("owned"):
        gaps.append({"type": "owned", "title": "缺少自有官方页/官方参数页信源",
                     "action": "建立官方商品页并用「官方页修复包」整改 robots/llms.txt/JSON-LD/FAQ"})
    if not by_type.get("third_party"):
        gaps.append({"type": "third_party", "title": "缺少第三方权威信源",
                     "action": "从 AI 引用发现候选 + 联系媒体评测/检测报告/百科/问答"})
    return {
        "total": len(rows), "by_type": by_type, "by_status": by_status,
        "gaps": gaps,
        "sources": [{"id": s.id, "source_type": s.source_type, "source_kind": s.source_kind,
                     "name": s.name, "url": s.url, "platform": s.platform, "status": s.status}
                    for s in rows[:20]],
    }


def build_content_strategy(db, product_id: int, persona: str = "general", custom_persona: str = "",
                           dimension: str = "") -> dict:
    """汇总 AI 推荐分析 + 历史发布效果，产出内容选题/渠道策略（供内容生成与前端展示）。"""
    product = db.get(Product, product_id)
    runs = (db.query(AiAnalysisRun)
            .filter(AiAnalysisRun.product_id == product_id)
            .order_by(AiAnalysisRun.id.desc()).limit(100).all())

    comp_map, comp_reasons = {}, {}
    why_counter, cit_map, missing_counter = {}, {}, {}
    for r in runs:
        for rec in _j(r.recommendations_json, []):
            if _target_model_rec(product, rec) if product else False:
                continue
            nm = " ".join(x for x in (rec.get("brand"), rec.get("model")) if x).strip()
            if not nm:
                continue
            c = comp_map.setdefault(nm, {"brand": rec.get("brand", ""), "model": rec.get("model", ""),
                                         "name": nm, "count": 0, "reasons": [], "key_params": ""})
            c["count"] += 1
            if rec.get("reason") and rec["reason"] not in c["reasons"]:
                c["reasons"].append(rec["reason"][:200])
            if rec.get("key_params") and not c["key_params"]:
                c["key_params"] = rec["key_params"][:200]
        for w in _j(r.why_json, []):
            w = str(w or "").strip()
            if w:
                why_counter[w] = why_counter.get(w, 0) + 1
                comp_reasons[w] = comp_reasons.get(w, 0) + 1
        for c in _j(r.citations_json, []):
            cu = str(c.get("url") or "").strip()
            key = cu or (str(c.get("site") or "") + "|" + str(c.get("title") or ""))
            if not key.strip("|"):
                continue
            item = cit_map.setdefault(key, {"site": c.get("site", ""), "title": c.get("title", ""),
                                            "url": cu, "count": 0, "platform": map_platform_from_source(
                                                str(c.get("site") or ""), cu, str(c.get("title") or ""))})
            item["count"] += 1
        for m in _j(r.missing_info_json, []):
            m = str(m or "").strip()
            if m:
                missing_counter[m] = missing_counter.get(m, 0) + 1

    competitors = sorted(comp_map.values(), key=lambda x: (-x["count"], x["name"]))[:10]
    citations = sorted(cit_map.values(), key=lambda x: (-x["count"], x.get("site", "")))[:12]
    missing_sorted = [k for k, _ in sorted(missing_counter.items(), key=lambda kv: (-kv[1], kv[0]))]

    # 资料缺口（含冲突/未核验参数提示）
    gap_items = []
    for m in missing_sorted[:10]:
        gap_items.append({"gap_type": "missing_info", "title": m, "detail": m,
                          "source_hint": "补充官方规格页 / 说明书 / 检测报告 / 实测数据（禁止编造）",
                          "priority": 70, "count": missing_counter[m]})
    if product:
        for p in product.params:
            if getattr(p, "conflict_flag", False):
                gap_items.append({"gap_type": "conflict_param",
                                  "title": f"核对冲突参数：{p.key}（{p.test_conditions or '无条件'}）",
                                  "detail": f"当前值 {p.value}{p.unit}，存在多处来源冲突，需人工核对原始证据",
                                  "source_hint": "回查商品说明书/官网原文核实", "priority": 85, "count": 1})

    # 选题：优先回应公开信息缺口 + 竞品被推荐原因 + 高频问题
    topics = []
    for m in missing_sorted[:5]:
        topics.append({"topic": f"围绕「{m}」做客观说明：只写已核验事实，缺失项写「官方参数未标注/建议咨询客服」",
                       "reason": "AI 推荐竞品时关注该信息，我方公开资料缺失（资料补充任务）",
                       "gap": m, "evidence_required": True})
    for w, cnt in sorted(why_counter.items(), key=lambda kv: -kv[1])[:4]:
        topics.append({"topic": f"解读选购标准「{w}」并结合已核验参数说明适配场景",
                       "reason": f"竞品被推荐原因（出现 {cnt} 次）", "evidence_required": False})
    if not topics:
        topics.append({"topic": "围绕重点用户问题与已核验参数做参数解读/选购建议",
                       "reason": "冷启动：暂无 AI 推荐分析数据", "evidence_required": False})

    sig = platform_signals(db, product_id)
    if not dimension:
        key_qs = (db.query(UserQuestion)
                  .filter(UserQuestion.product_id == product_id, UserQuestion.is_key.is_(True)).all())
        dimension = question_miner.dominant_dimension(key_qs) if key_qs else ""
    ch = content_writer.recommend_platforms(
        "custom" if persona == "custom" else persona, custom_text=custom_persona,
        signals=sig, dimension=dimension,
    )
    return {
        "product_id": product_id,
        "generated_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        "runs_used": len(runs),
        "competitors": competitors,
        "competitor_reasons": [k for k, _ in sorted(why_counter.items(), key=lambda kv: (-kv[1], kv[0]))][:12],
        "citations": citations,
        "missing_info": missing_sorted[:12],
        "missing_info_counts": [{"text": k, "count": missing_counter[k]} for k in missing_sorted[:12]],
        "history_effect": _publication_history(db, product_id),
        "data_gaps": gap_items,
        "source_structure": source_structure(db, product_id),
        "topics": topics[:8],
        "channel_strategy": {
            "persona": ch["persona"], "persona_label": ch["persona_label"],
            "top": ch["top"], "recommendations": ch["recommendations"],
            "signals_applied": ch["signals_applied"], "algorithm": ch["algorithm"],
            "dimension": ch.get("dimension", ""),
            "dimension_label": ch.get("dimension_label", ""),
            "dimension_channels": ch.get("dimension_channels", ""),
        },
    }


def sync_gap_tasks(db, product_id: int) -> list:
    """把 AI 分析 missing_info 与冲突参数同步为资料补充任务；返回新建任务字典列表。"""
    existing = {normalize_title(t.title) for t in
                db.query(DataGapTask).filter(DataGapTask.product_id == product_id).all()}
    created = []

    def _add(gap_type, title, detail, hint, priority, run_id=None):
        key = normalize_title(title)
        if not title or key in existing:
            return
        t = DataGapTask(product_id=product_id, gap_type=gap_type, title=title[:256],
                        detail=detail[:1000], source_hint=hint[:500], priority=priority,
                        status="open", related_run_id=run_id)
        db.add(t)
        existing.add(key)
        created.append(t)

    runs = (db.query(AiAnalysisRun).filter(AiAnalysisRun.product_id == product_id)
            .order_by(AiAnalysisRun.id.desc()).limit(100).all())
    seen_text = set()
    for r in runs:
        for m in _j(r.missing_info_json, []):
            m = str(m or "").strip()
            if not m or m in seen_text:
                continue
            seen_text.add(m)
            hint = "补充官方规格页 / 说明书 / 检测报告 / 实测数据（需有出处，禁止编造）"
            if any(k in m for k in ("实测", "测试", "分贝", "噪声", "功率", "耗电")):
                hint = "补充带测试条件的实测/检测报告（注明测试距离、档位、环境）"
            _add("missing_info", m, m, hint, 70, r.id)

    product = db.get(Product, product_id)
    if product:
        for p in product.params:
            if getattr(p, "conflict_flag", False):
                title = f"核对冲突参数：{p.key}（{p.test_conditions or '无条件'}）"
                _add("conflict_param", title,
                     f"当前值 {p.value}{p.unit}，存在多处来源冲突，需人工核对原始证据",
                     "回查商品说明书/官网原文核实并保留原文证据", 85)
    db.commit()
    for t in created:
        db.refresh(t)
    return [gap_task_dict(t) for t in created]


def gap_task_dict(t: DataGapTask) -> dict:
    return {
        "id": t.id, "product_id": t.product_id, "gap_type": t.gap_type,
        "title": t.title or "", "detail": t.detail or "", "source_hint": t.source_hint or "",
        "priority": t.priority or 0, "status": t.status or "open",
        "related_run_id": t.related_run_id,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }
