# -*- coding: utf-8 -*-
"""模块七：GEO 效果监测与反馈（v0.7）。

- 使用相同问题集做发布前（baseline）vs 发布后（post）对比；
- 输出 品牌提及率 / 商品型号提及率 / 正向推荐率 / 负面提及率 / 首位推荐率 /
  官方内容引用率 / 我方内容引用率 / 商品参数准确率，每个指标附计算公式与有效样本量；
- 支持按商品、AI 平台（engine）、问题、发布时间、渠道以及具体发布任务筛选。
"""
import json
from datetime import datetime, timedelta
from urllib.parse import urlparse

from ..models import AiAnalysisRun, ContentArticle, ContentPublication, IndexMonitorRecord, Product, UserQuestion
from ..templates import PLATFORM_MAP
from . import geo_strategy

METRIC_DEFS = [
    {"key": "brand_mention_rate", "label": "品牌提及率",
     "formula": "回答中出现目标品牌的样本数 ÷ 有效样本数", "n_field": "有效样本数 = 选中 AI 分析记录条数"},
    {"key": "model_mention_rate", "label": "商品型号提及率",
     "formula": "回答中出现目标型号（整词匹配）的样本数 ÷ 有效样本数", "n_field": "有效样本数 = 选中 AI 分析记录条数"},
    {"key": "positive_rate", "label": "正向推荐率",
     "formula": "对目标型号有正向推荐且无负面的样本数 ÷ 有效样本数", "n_field": "有效样本数 = 选中 AI 分析记录条数"},
    {"key": "negative_rate", "label": "负面提及率",
     "formula": "对目标型号有负面表述的样本数 ÷ 有效样本数", "n_field": "有效样本数 = 选中 AI 分析记录条数"},
    {"key": "first_rate", "label": "首位推荐率",
     "formula": "推荐列表排名第 1 的是目标型号的样本数 ÷ 有效样本数", "n_field": "有效样本数 = 选中 AI 分析记录条数"},
    {"key": "official_citation_rate", "label": "官方内容引用率",
     "formula": "至少引用 1 条官方来源（官网/官方旗舰店等）的样本数 ÷ 有效样本数", "n_field": "有效样本数 = 选中 AI 分析记录条数"},
    {"key": "content_citation_rate", "label": "我方内容引用率",
     "formula": "引用了我方已发布内容链接的样本数 ÷ 有效样本数", "n_field": "有效样本数 = 选中 AI 分析记录条数"},
    {"key": "param_accuracy", "label": "商品参数准确率",
     "formula": "目标型号相关参数陈述中与已核验知识库一致的数量 ÷ 参数陈述总数",
     "n_field": "有效样本数 = 参数陈述总数（无参数陈述则为 0，不参与准确率计算）"},
]


def _j(s, default):
    try:
        return json.loads(s) if s else default
    except Exception:
        return default


def _norm_q(s: str) -> str:
    import re
    return re.sub(r"[\s，。？！、,.?!：:；;（）()「」“”\"'\-—…·]", "", str(s or "")).lower()


def _parse_dt(s: str, end=False):
    if not s:
        return None
    s = str(s).strip()
    try:
        if len(s) <= 10:
            dt = datetime.fromisoformat(s + "T00:00:00")
            if end:
                dt = dt.replace(hour=23, minute=59, second=59)
            return dt
        return datetime.fromisoformat(s.replace("Z", ""))
    except Exception:
        return None


def monitor_dict(r: IndexMonitorRecord) -> dict:
    return {
        "id": r.id, "product_id": r.product_id, "publication_id": r.publication_id,
        "article_id": r.article_id, "channel": r.channel or "", "url": r.url or "",
        "index_status": r.index_status or "unknown", "engine": r.engine or "",
        "note": r.note or "", "checked_by": r.checked_by or "",
        "checked_at": r.checked_at.isoformat() if r.checked_at else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _run_metrics(r: AiAnalysisRun, published_urls: list) -> dict:
    m = _j(r.metrics_json, {}) or {}
    citations = _j(r.citations_json, [])
    content_cited = bool(m.get("content_cited")) or bool(geo_strategy.run_cited_urls(citations, published_urls))
    out = {
        "brand_mentioned": bool(m.get("brand_mentioned", r.brand_mentioned)),
        "model_mentioned": bool(m.get("model_mentioned", r.model_mentioned)),
        "positive_recommendation": bool(m.get("positive_recommendation", r.positive_recommendation)),
        "negative_mentioned": bool(m.get("negative_mentioned", r.negative_mentioned)),
        "first_recommendation": bool(m.get("first_recommendation", r.first_recommendation)),
        "official_cited": bool(m.get("official_cited", r.official_cited)),
        "content_cited": content_cited,
        "param_accuracy": m.get("param_accuracy", r.param_accuracy),
        "param_claims_total": int(m.get("param_claims_total") or 0),
        "param_claims_correct": int(m.get("param_claims_correct") or 0),
    }
    return out


def aggregate_runs(runs: list, published_urls: list) -> dict:
    n = len(runs)
    if not n:
        return {"sample_size": 0, "counts": {}, "rates": {d["key"]: None for d in METRIC_DEFS},
                "param_accuracy": None, "param_claims_total": 0, "param_claims_correct": 0,
                "param_accuracy_valid_sample": 0}
    counts = {k: 0 for k in ("brand_mentioned", "model_mentioned", "positive_recommendation",
                             "negative_mentioned", "first_recommendation", "official_cited", "content_cited")}
    pc_total = pc_ok = 0
    for r in runs:
        m = _run_metrics(r, published_urls)
        for k in counts:
            counts[k] += 1 if m[k] else 0
        pc_total += m["param_claims_total"]
        pc_ok += m["param_claims_correct"]
    def rate(k):
        return round(counts[k] / n, 4)
    return {
        "sample_size": n,
        "counts": counts,
        "rates": {
            "brand_mention_rate": rate("brand_mentioned"),
            "model_mention_rate": rate("model_mentioned"),
            "positive_rate": rate("positive_recommendation"),
            "negative_rate": rate("negative_mentioned"),
            "first_rate": rate("first_recommendation"),
            "official_citation_rate": rate("official_cited"),
            "content_citation_rate": rate("content_cited"),
            "param_accuracy": round(pc_ok / pc_total, 4) if pc_total else None,
        },
        "param_accuracy": round(pc_ok / pc_total, 4) if pc_total else None,
        "param_claims_total": pc_total,
        "param_claims_correct": pc_ok,
        "param_accuracy_valid_sample": pc_total,
    }


def _qkey(r: AiAnalysisRun) -> str:
    if r.question_id:
        return f"q{r.question_id}"
    return "t:" + _norm_q(r.question_text)


def _sample_index(r) -> int:
    try:
        return int(getattr(r, "sample_index", 1) or 1)
    except Exception:
        return 1


def _engine_counts(runs: list) -> dict:
    out = {}
    for r in runs:
        e = r.engine or "unknown"
        out[e] = out.get(e, 0) + 1
    return out


def compute_measurement(base_all: list, post_all: list, base_m: list, post_m: list, common: set,
                        min_repeats: int = 3) -> dict:
    """采样充分性检查（v0.7.3）：GEO 回答非确定性，每引擎每问题每阶段建议 N>=3 次重复采样。"""
    cmp_base = _engine_counts(base_m)
    cmp_post = _engine_counts(post_m)
    engines = sorted(set(cmp_base) | set(cmp_post))
    ok = bool(common) and bool(engines) and all(
        cmp_base.get(e, 0) >= min_repeats and cmp_post.get(e, 0) >= min_repeats for e in engines)
    if not common:
        warning = "尚无同一问题集的基线/发布后配对样本：请用相同问题先做基线，再在发布后复测"
    elif not ok:
        warning = (f"重复采样不足（建议每引擎每问题每阶段 ≥{min_repeats} 次）：当前配对样本基线 "
                   f"{cmp_base or '无'} / 复测 {cmp_post or '无'}；单次回答波动大，不能据此判定 GEO 效果")
    else:
        warning = ""
    return {
        "min_repeats": min_repeats,
        "baseline_by_engine": _engine_counts(base_all),
        "post_by_engine": _engine_counts(post_all),
        "comparison": {
            "baseline_by_engine": cmp_base, "post_by_engine": cmp_post,
            "engines": engines, "repeats_ok": ok, "warning": warning,
        },
    }


def compute_coverage(all_runs: list, all_pubs: list, monitors: list) -> dict:
    """有效覆盖（v0.7.3）：已发布 URL → 是否被收录 → 是否被 AI 回答引用，替代只看「发布篇数」。"""
    pubs = [p for p in all_pubs if (p.status or "") == "published" and (p.url or "").strip()]
    url_items = {}
    for p in pubs:
        u = p.url.strip()
        if u in url_items:
            continue
        dt = p.finished_at or p.updated_at or p.created_at
        url_items[u] = {
            "url": u, "platform": p.platform or "",
            "platform_label": p.platform_label or PLATFORM_MAP.get(p.platform or "", {}).get("name", p.platform or ""),
            "publication_id": p.id, "published_at": dt.isoformat() if dt else None,
        }
    monitors_sorted = sorted(monitors, key=lambda x: (
        (x.checked_at or x.created_at) or datetime.min, x.id or 0))
    cited_hits = {u: 0 for u in url_items}
    for r in all_runs:
        cits = _j(r.citations_json, []) or []
        for u in set(geo_strategy.run_cited_urls(cits, list(url_items.keys()))):
            cited_hits[u] = cited_hits.get(u, 0) + 1
    rows = []
    for u, item in url_items.items():
        st = "unmonitored"
        for m in monitors_sorted:
            if (m.url or "").strip() and geo_strategy._url_match(m.url.strip(), u):
                st = m.index_status or "unknown"
        rows.append({**item, "index_status": st, "indexed": st == "indexed",
                     "cited": cited_hits.get(u, 0) > 0, "cited_runs": cited_hits.get(u, 0)})
    by_platform = {}
    for row in rows:
        key = row["platform"] or "unknown"
        d = by_platform.setdefault(key, {"platform": key, "platform_label": row["platform_label"],
                                         "published": 0, "indexed": 0, "cited": 0})
        d["published"] += 1
        d["indexed"] += 1 if row["indexed"] else 0
        d["cited"] += 1 if row["cited"] else 0
    total = len(rows)
    indexed = sum(1 for x in rows if x["indexed"])
    cited = sum(1 for x in rows if x["cited"])
    return {
        "published_count": total,
        "indexed_count": indexed,
        "cited_count": cited,
        "index_rate": round(indexed / total, 4) if total else None,
        "citation_rate": round(cited / total, 4) if total else None,
        "by_platform": sorted(by_platform.values(), key=lambda x: -x["published"]),
        "urls": rows[:100],
        "note": "有效覆盖 = 已发布且有链接的我方 URL 中，被收录（收录监测记录）或被 AI 回答引用的数量；未收录/未引用同样计入分母",
    }


def _delta(base: dict, post: dict) -> dict:
    out = {}
    for d in METRIC_DEFS:
        k = d["key"]
        b, p = base["rates"].get(k), post["rates"].get(k)
        out[k] = round(p - b, 4) if (b is not None and p is not None) else None
    return out


def overview(db, product_id: str = "", engine: str = "", question_id: str = "", channel: str = "",
             date_from: str = "", date_to: str = "", publication_id: str = "") -> dict:
    """效果监测总览。product_id 为空时返回可用筛选选项（不返回数据）。"""
    pid = int(product_id) if str(product_id).strip().isdigit() else None
    product = db.get(Product, pid) if pid else None
    channels_avail = []

    if not product:
        return {
            "product_id": None, "metric_definitions": METRIC_DEFS,
            "baseline": aggregate_runs([], []), "post": aggregate_runs([], []),
            "comparison": {"available": False, "reason": "请选择商品"},
            "measurement": compute_measurement([], [], [], [], set()),
            "coverage": compute_coverage([], [], []),
            "trend": [], "available": {"engines": [], "questions": [], "channels": []},
        }

    # 发布记录 / 已发布链接
    all_pubs = (db.query(ContentPublication)
                .join(ContentArticle, ContentPublication.article_id == ContentArticle.id)
                .filter(ContentArticle.product_id == product.id).all())
    published_urls = [p.url for p in all_pubs if p.status == "published" and p.url and p.url.strip()]
    all_product_runs = (db.query(AiAnalysisRun)
                        .filter(AiAnalysisRun.product_id == product.id)
                        .order_by(AiAnalysisRun.created_at.asc(), AiAnalysisRun.id.asc()).all())
    monitors_all = (db.query(IndexMonitorRecord)
                    .filter(IndexMonitorRecord.product_id == product.id).all())

    query = db.query(AiAnalysisRun).filter(AiAnalysisRun.product_id == product.id)
    if engine.strip():
        query = query.filter(AiAnalysisRun.engine == engine.strip())
    if str(question_id).strip().isdigit():
        query = query.filter(AiAnalysisRun.question_id == int(question_id))
    df, dt = _parse_dt(date_from), _parse_dt(date_to, end=True)
    if df:
        query = query.filter(AiAnalysisRun.created_at >= df)
    if dt:
        query = query.filter(AiAnalysisRun.created_at <= dt)
    runs = query.order_by(AiAnalysisRun.created_at.asc(), AiAnalysisRun.id.asc()).all()

    # 渠道 / 发布任务 → cutoff（发布时点）与渠道过滤
    cutoff = None
    ch_key = ""
    pub_sel = None
    if str(publication_id).strip().isdigit():
        pub_sel = next((p for p in all_pubs if p.id == int(publication_id)), None)
        if pub_sel:
            ch_key = pub_sel.platform or ""
            cutoff = pub_sel.finished_at or pub_sel.updated_at or pub_sel.created_at
    if channel.strip():
        ch_key = geo_strategy.map_channel_to_platform(channel.strip()) or channel.strip()
    if not cutoff and ch_key:
        pl_pubs = [p for p in all_pubs if p.status == "published" and p.platform == ch_key]
        times = [p.finished_at or p.updated_at or p.created_at for p in pl_pubs if (p.finished_at or p.updated_at or p.created_at)]
        cutoff = min(times) if times else None
    if not cutoff and not ch_key:
        times = [p.finished_at or p.updated_at or p.created_at for p in all_pubs
                 if p.status == "published" and (p.finished_at or p.updated_at or p.created_at)]
        # 未选渠道时：如已有发布记录，以最早发布时点作为自动切分点（显式 phase 优先）
        cutoff = min(times) if times else None

    tagged = []
    for r in runs:
        phase = (r.phase or "").lower()
        if phase in ("baseline", "post"):
            ph = phase
        else:
            ph = "post" if (cutoff and r.created_at and r.created_at >= cutoff) else "baseline"
        tagged.append((r, ph))

    base_all = [r for r, ph in tagged if ph == "baseline"]
    post_all = [r for r, ph in tagged if ph == "post"]
    base_stats = aggregate_runs(base_all, published_urls)
    post_stats = aggregate_runs(post_all, published_urls)

    # 相同问题集交集 → 对比
    base_keys = {_qkey(r) for r in base_all}
    post_keys = {_qkey(r) for r in post_all}
    common = base_keys & post_keys
    base_m = [r for r in base_all if _qkey(r) in common]
    post_m = [r for r in post_all if _qkey(r) in common]
    measurement = compute_measurement(base_all, post_all, base_m, post_m, common)
    if common and base_m and post_m:
        bm, pm = aggregate_runs(base_m, published_urls), aggregate_runs(post_m, published_urls)
        comparison = {
            "available": True,
            "matched_question_count": len(common),
            "matched_question_keys": sorted(common),
            "baseline": bm, "post": pm, "delta": _delta(bm, pm),
            "note": "仅纳入发布前、发布后都有样本的同一问题集（交集），保证可比性",
        }
    else:
        comparison = {
            "available": False, "matched_question_count": len(common),
            "reason": "同一问题集在发布前后尚无可配对样本（请用相同问题在做基线测试与发布后复测）",
            "baseline": aggregate_runs([], []), "post": aggregate_runs([], []),
            "delta": {d["key"]: None for d in METRIC_DEFS},
        }

    trend = []
    for r, ph in tagged:
        m = _run_metrics(r, published_urls)
        trend.append({
            "run_id": r.id, "created_at": r.created_at.isoformat() if r.created_at else None,
            "phase": ph, "engine": r.engine, "question_id": r.question_id,
            "sample_index": _sample_index(r), "source": r.source or "",
            "question": (r.question_text or "")[:80],
            "metrics": {k: m[k] for k in counts_keys()},
            "param_accuracy": m["param_accuracy"],
            "param_claims_total": m["param_claims_total"],
        })

    # 可用筛选项
    engines = sorted({r.engine for r in all_product_runs if r.engine})
    qs = db.query(UserQuestion).filter(UserQuestion.product_id == product.id).order_by(UserQuestion.id.asc()).all()
    questions = [{"id": q.id, "intent": q.intent, "question": q.question, "is_key": bool(q.is_key)} for q in qs]
    pub_channels = sorted({p.platform for p in all_pubs if p.platform})
    mon_channels = sorted({(r.channel or "") for r in
                           db.query(IndexMonitorRecord).filter(IndexMonitorRecord.product_id == product.id).all()
                           if r.channel})
    channels = sorted(set(pub_channels) | set(mon_channels))
    pubs_list = [{"id": p.id, "platform": p.platform, "platform_label": p.platform_label,
                  "status": p.status, "url": p.url,
                  "article_id": p.article_id,
                  "published_at": (p.finished_at or p.updated_at or p.created_at).isoformat()
                  if (p.finished_at or p.updated_at or p.created_at) else None}
                 for p in all_pubs]

    return {
        "product_id": product.id, "product_name": product.name,
        "filters": {"engine": engine, "question_id": question_id, "channel": ch_key,
                    "date_from": date_from, "date_to": date_to, "publication_id": publication_id},
        "cutoff": cutoff.isoformat() if cutoff else None,
        "metric_definitions": METRIC_DEFS,
        "baseline": base_stats,
        "post": post_stats,
        "comparison": comparison,
        "measurement": measurement,
        "coverage": compute_coverage(all_product_runs, all_pubs, monitors_all),
        "trend": trend,
        "available": {
            "engines": engines, "questions": questions,
            "channels": [{"key": c, "name": PLATFORM_MAP.get(c, {}).get("name", c)} for c in channels],
            "publications": pubs_list,
        },
    }


def counts_keys():
    return ("brand_mentioned", "model_mentioned", "positive_recommendation",
            "negative_mentioned", "first_recommendation", "official_cited", "content_cited")
