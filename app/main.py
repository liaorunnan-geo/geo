# -*- coding: utf-8 -*-
"""GEO 商品知识库服务（模块一：商品信息采集与商品知识库管理）。

- 前端 SPA：app/static/（GET /）
- 采集 Agent：app/agent/（链接 / 文本 / PDF / Excel / 图片 → 提取 → 清洗 → 草稿入待核验）
- 存储：PostgreSQL（DATABASE_URL）；每条参数保留数据来源与测试条件，人工核验后入库
"""
import json
import os
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import schemas, templates
from .agent import (
    ai_analyzer,
    content_writer,
    cover_maker,
    effect_monitor,
    factlib,
    geo_strategy,
    orchestrator,
    pipeline,
    publish_orchestrator,
    question_miner,
    site_audit,
    skills,
    snapshots,
    source_registry,
)
from .db import Base, SessionLocal, engine, get_db
from .models import (
    AiAnalysisRun,
    AiTrafficRecord,
    AuditLog,
    CollectionJob,
    ContentArticle,
    ContentPublication,
    ContentReview,
    DataGapTask,
    GeoSource,
    IndexMonitorRecord,
    Product,
    ProductEvidence,
    ProductParam,
    ProductParamVersion,
    UserQuestion,
    utcnow,
)

APP_VERSION = os.getenv("APP_VERSION", "0.9.0")
BASE_DIR = Path(__file__).resolve().parent
MAX_UPLOAD = 25 * 1024 * 1024

BASIC_FIELD_MAP = {
    "name": ("基础信息", "名称"),
    "brand": ("基础信息", "品牌"),
    "model": ("基础信息", "型号"),
    "price": ("基础信息", "售价"),
    "release_date": ("基础信息", "上市时间"),
}

AUDIT_ACTIONS = {
    "submit": ("pending_review", "提交审核"),
    "approve": ("verified", "审核通过，入库"),
    "reject": ("rejected", "驳回"),
    "reset": ("draft", "退回草稿修改"),
}


@asynccontextmanager
async def lifespan(_: FastAPI):
    from .migrate import run_migrations
    Base.metadata.create_all(bind=engine)
    # v0.7：幂等迁移（旧表加列/回填，保留历史业务数据；兼容 PostgreSQL / SQLite）
    try:
        run_migrations(engine)
    except Exception as e:  # 迁移失败不静默：记录并抛出，避免带病启动
        raise RuntimeError(f"数据库迁移失败：{e}") from e
    os.makedirs(pipeline.UPLOADS_DIR, exist_ok=True)
    # 模块四升级：新流程「生成即待人工审核」，旧版遗留 draft 统一迁移进待审核队列
    with SessionLocal() as s:
        migrated = (s.query(ContentArticle)
                    .filter(ContentArticle.status == "draft")
                    .update({ContentArticle.status: "pending_review"}, synchronize_session=False))
        if migrated:
            s.commit()
    yield


app = FastAPI(title="GEO 商品知识库", version=APP_VERSION, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


# ---------------------------------------------------------------- 基础

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(str(BASE_DIR / "static" / "index.html"))


@app.get("/health")
def health():
    return {"status": "ok", "service": "geo-web", "version": APP_VERSION}


@app.get("/api/info")
def info():
    return {
        "project": "GEO（生成式引擎优化）实践项目 · 模块一 商品信息采集与商品知识库",
        "repo": "https://github.com/liaorunnan-geo/geo",
        "version": APP_VERSION,
        "endpoints": ["/", "/health", "/api/meta", "/api/products", "/api/collect", "/api/jobs",
                      "/api/questions", "/api/ai-analysis/runs", "/api/content/articles",
                      "/api/content/review-queue", "/api/content/skills", "/api/content/recommend",
                      "/api/products/{id}/content/generate-batch", "/api/content/articles/{id}/recheck",
                      "/api/content/articles/review-batch", "/api/publish/tasks/batch",
                      "/api/publish/tasks", "/api/publish/queue", "/api/publish/queue/next",
                      "/api/publish/summary", "/api/stats", "/api/geo/site-audit",
                      "/api/products/{id}/sources", "/api/products/{id}/sources/discover-from-citations",
                      "/api/products/{id}/sources/official-fixpack",
                      "/api/ai-traffic",
                      "/api/effect/overview", "/api/effect/monitor",
                      "/api/products/{id}/content-strategy", "/api/products/{id}/gap-tasks",
                      "/api/products/{id}/conflicts", "/api/params/{id}/versions"],
    }


@app.get("/api/meta")
def meta():
    return templates.meta()


# ---------------------------------------------------------------- 序列化

_CAT_ORDER = {c: i for i, c in enumerate(templates.CATEGORIES)}
_FIELD_ORDER = {
    (c, k): i for c in templates.CATEGORIES for i, (k, _) in enumerate(templates.FIELD_HINTS[c])
}


def _iso(dt):
    return dt.isoformat() if dt else None


def _maybe_json(s):
    try:
        return json.loads(s) if s else s
    except Exception:
        return s or ""


def param_dict(p: ProductParam) -> dict:
    status = p.verify_status or ("verified" if p.verified else "pending")
    return {
        "id": p.id, "product_id": p.product_id, "category": p.category, "key": p.key,
        "value": p.value, "unit": p.unit, "raw_unit": p.raw_unit or "",
        "source": p.source, "source_url": p.source_url,
        "evidence_quote": p.evidence_quote or "",
        "test_conditions": p.test_conditions,
        "verified": bool(p.verified), "verify_status": status,
        "conflict_flag": bool(p.conflict_flag),
        "conflict_detail": _maybe_json(p.conflict_detail) if p.conflict_detail else "",
        "extract_method": p.extract_method or "manual",
        "version": int(p.version or 1),
        "created_at": _iso(p.created_at), "updated_at": _iso(p.updated_at),
    }


def sort_params(params):
    return sorted(
        params,
        key=lambda p: (_CAT_ORDER.get(p.category, 99), _FIELD_ORDER.get((p.category, p.key), 999), p.id or 0),
    )


def product_brief(p: Product) -> dict:
    params = p.params
    keys = {(x.category, x.key) for x in params}
    return {
        "id": p.id, "name": p.name, "brand": p.brand or "", "model": p.model or "",
        "category": p.category or "", "price": p.price or "", "release_date": p.release_date or "",
        "status": p.status,
        "param_count": len(params),
        "verified_count": sum(1 for x in params if x.verified),
        "pending_count": sum(1 for x in params if not x.verified and not x.conflict_flag),
        "conflict_count": sum(1 for x in params if x.conflict_flag),
        "completeness": templates.completeness(keys),
        "created_at": _iso(p.created_at), "updated_at": _iso(p.updated_at),
    }


def product_detail(p: Product) -> dict:
    d = product_brief(p)
    d["params"] = [param_dict(x) for x in sort_params(p.params)]
    d["evidence"] = [
        {"id": e.id, "type": e.type, "title": e.title, "url": e.url, "note": e.note, "created_at": _iso(e.created_at)}
        for e in sorted(p.evidence, key=lambda e: e.id or 0, reverse=True)
    ]
    d["audits"] = [
        {"id": a.id, "action": a.action, "detail": a.detail, "created_at": _iso(a.created_at)}
        for a in sorted(p.audits, key=lambda a: a.id or 0, reverse=True)
    ]
    return d


def job_dict(j: CollectionJob) -> dict:
    return {
        "id": j.id, "product_id": j.product_id, "input_type": j.input_type,
        "input_summary": j.input_summary, "status": j.status, "log": j.log or "",
        "created_at": _iso(j.created_at), "finished_at": _iso(j.finished_at),
    }


_INTENT_ORDER = {n: i for i, n in enumerate(templates.QUESTION_INTENTS)}


def question_dict(q: UserQuestion, product_name: str = "") -> dict:
    dim = question_miner.effective_dimension(q)
    try:
        elements = json.loads(q.intent_elements_json or "{}")
    except Exception:
        elements = {}
    d = {
        "id": q.id, "product_id": q.product_id, "intent": q.intent, "question": q.question,
        "advantage": q.advantage or "", "rationale": q.rationale or "",
        "priority": q.priority or 0, "is_key": bool(q.is_key), "source": q.source or "",
        "intent_dimension": dim, "intent_dimension_label": question_miner.DIMENSION_LABELS.get(dim, dim),
        "intent_elements": elements if isinstance(elements, dict) else {},
        "content_form": q.content_form or question_miner.DIMENSION_CONTENT_FORMS.get(dim, ""),
        "channel_suggestion": q.channel_suggestion or question_miner.DIMENSION_CHANNELS.get(dim, ""),
        "funnel_stage": q.funnel_stage or question_miner.DIMENSION_DEFAULT_FUNNEL.get(dim, ""),
        "created_at": _iso(q.created_at), "updated_at": _iso(q.updated_at),
    }
    if product_name:
        d["product_name"] = product_name
    return d


def sort_questions(qs):
    return sorted(
        qs,
        key=lambda q: (0 if q.is_key else 1, _INTENT_ORDER.get(q.intent, 99), -(q.priority or 0), q.id or 0),
    )


def _ensure_key_capacity(db: Session, pid: int):
    n = db.query(UserQuestion).filter(
        UserQuestion.product_id == pid, UserQuestion.is_key.is_(True)
    ).count()
    if n >= question_miner.KEY_MAX:
        raise HTTPException(400, f"重点问题最多 {question_miner.KEY_MAX} 个（当前 {n} 个），请先取消一个再设新的")


def _get_product_or_404(db: Session, pid: int) -> Product:
    p = db.get(Product, pid)
    if not p:
        raise HTTPException(404, "商品不存在")
    return p


BASIC_FIELD_BY_KEY = {v[1]: k for k, v in BASIC_FIELD_MAP.items()}
BASIC_FIELD_BY_KEY.update({"价格": "price"})


def _write_param_version(db: Session, prm: ProductParam, change_type: str,
                         changed_by: str = "", change_note: str = ""):
    db.add(ProductParamVersion(
        product_id=prm.product_id, param_id=prm.id, version=prm.version or 1,
        category=prm.category, key=prm.key, value=prm.value, unit=prm.unit or "",
        raw_unit=prm.raw_unit or "", source=prm.source or "", source_url=prm.source_url or "",
        test_conditions=prm.test_conditions or "", evidence_quote=prm.evidence_quote or "",
        verify_status=prm.verify_status or "pending", conflict_flag=bool(prm.conflict_flag),
        change_type=change_type, changed_by=changed_by, change_note=change_note,
    ))


def _conflict_sig(p: ProductParam):
    return (p.category, p.key, factlib.normalize_condition(p.test_conditions or ""))


def _mark_param_conflict(db: Session, prm: ProductParam, detail: str, note: str):
    if prm.conflict_flag and prm.verify_status == "conflict" and not prm.verified:
        prm.conflict_detail = detail
        return False
    prm.conflict_flag = True
    prm.verify_status = "conflict"
    prm.verified = False
    prm.conflict_detail = detail
    prm.version = (prm.version or 1) + 1
    _write_param_version(db, prm, "update", "conflict_detector", note)
    return True


def _mark_conflicts_for_param_db(db: Session, product: Product, prm: ProductParam) -> int:
    """同（类别+参数名+测试条件）不同值 → 新参数与已有冲突参数都标记为待人工核验。"""
    if prm.id is None:
        db.flush()
    siblings = (db.query(ProductParam)
                .filter(ProductParam.product_id == product.id,
                        ProductParam.category == prm.category,
                        ProductParam.key == prm.key,
                        ProductParam.id != prm.id).all())
    conflicts = 0
    sig = _conflict_sig(prm)
    for ep in siblings:
        if _conflict_sig(ep) != sig:
            continue
        if factlib.values_equal(ep.value, ep.unit, prm.value, prm.unit):
            continue
        detail = json.dumps({
            "reason": "同参数同测试条件出现不同数值，待人工核验",
            "candidates": [
                {"source": "existing", "param_id": ep.id, "value": ep.value, "unit": ep.unit,
                 "test_conditions": ep.test_conditions, "source_label": ep.source},
                {"source": "new", "param_id": prm.id, "value": prm.value, "unit": prm.unit,
                 "test_conditions": prm.test_conditions, "source_label": prm.source},
            ],
        }, ensure_ascii=False)
        _mark_param_conflict(db, ep, detail, "检测到同条件不同值的数据冲突，标记待人工核验")
        if not prm.conflict_flag:
            prm.conflict_flag = True
            prm.verify_status = "conflict"
            prm.verified = False
        prm.conflict_detail = detail
        conflicts += 1
    return conflicts


def detect_conflicts_for_product_db(db: Session, product: Product) -> list:
    """全量数据冲突检测：返回冲突组列表，并把冲突参数标为 conflict（待人工核验）。"""
    params = db.query(ProductParam).filter(ProductParam.product_id == product.id).all()
    groups = {}
    for p in params:
        groups.setdefault(_conflict_sig(p), []).append(p)
    conflicts = []
    for sig, items in groups.items():
        sigs = {factlib.value_signature(x.value, x.unit) for x in items}
        if len(sigs) <= 1:
            continue
        detail = json.dumps({
            "reason": "同参数同测试条件出现多个不同数值，待人工核验",
            "candidates": [
                {"param_id": x.id, "value": x.value, "unit": x.unit, "raw_unit": x.raw_unit,
                 "source": x.source, "evidence_quote": x.evidence_quote,
                 "extract_method": x.extract_method} for x in items
            ],
        }, ensure_ascii=False)
        for x in items:
            _mark_param_conflict(db, x, detail, "全量冲突检测：同条件存在不同数值")
        conflicts.append({
            "category": sig[0], "key": sig[1], "test_conditions": items[0].test_conditions or "",
            "candidates": [
                {"param_id": x.id, "value": x.value, "unit": x.unit, "raw_unit": x.raw_unit,
                 "source": x.source, "evidence_quote": x.evidence_quote,
                 "verify_status": x.verify_status, "verified": bool(x.verified)} for x in items
            ],
        })
    return conflicts


def _sync_basic_param(db: Session, product: Product, field: str, source_label: str = "人工修改"):
    """商品基础字段 ↔ 基础信息参数 双向同步（含清空删除、版本记录、核验重置、冲突检测）。"""
    cat, key = BASIC_FIELD_MAP[field]
    val = str(getattr(product, field) or "").strip()
    unit = "元" if field == "price" else ""
    existing = [x for x in db.query(ProductParam).filter(
        ProductParam.product_id == product.id, ProductParam.category == cat,
        ProductParam.key == key).all()]
    if not val:
        for x in existing:
            _write_param_version(db, x, "delete", source_label, f"基础信息「{key}」清空，同步删除参数")
            db.delete(x)
        return
    if existing:
        x = existing[0]
        for extra in existing[1:]:
            _write_param_version(db, extra, "delete", source_label, "基础信息重复项清理")
            db.delete(extra)
        if (x.value or "").strip() != val:
            x.value = val
            x.unit = unit
            x.raw_unit = unit
            x.source = source_label
            x.evidence_quote = f"{key}：{val}（基础信息同步）"
            x.extract_method = "manual"
            x.verified = False
            x.verify_status = "pending"
            x.conflict_flag = False
            x.conflict_detail = ""
            x.version = (x.version or 1) + 1
            db.flush()
            _write_param_version(db, x, "update", source_label, f"基础信息同步：{key} → {val}")
            _mark_conflicts_for_param_db(db, product, x)
    else:
        x = ProductParam(
            product_id=product.id, category=cat, key=key, value=val, unit=unit,
            raw_unit=unit, source=source_label, source_url="",
            test_conditions="", evidence_quote=f"{key}：{val}（基础信息录入）",
            extract_method="manual", verified=False, verify_status="pending", version=1,
        )
        db.add(x)
        db.flush()
        _write_param_version(db, x, "create", source_label, "基础信息同步创建")


def _upsert_basic_params(db: Session, product: Product, fields, source_label="人工录入"):
    """把商品基础字段同步为「基础信息」类参数（包括修改与清空）。"""
    for field in fields:
        if field not in BASIC_FIELD_MAP:
            continue
        _sync_basic_param(db, product, field, source_label)
    db.flush()


def _load_article_questions(db: Session, article: ContentArticle) -> list:
    meta = _j(article.meta_json, {})
    ids = [int(q.get("id")) for q in (meta.get("target_questions") or []) if str(q.get("id") or "").isdigit()]
    if ids:
        rows = db.query(UserQuestion).filter(UserQuestion.id.in_(ids)).all()
        if rows:
            return rows
    return db.query(UserQuestion).filter(UserQuestion.product_id == article.product_id).limit(20).all()


def _recompute_article_checks(db: Session, article: ContentArticle, facts_used=None):
    """按当前已核验知识库重新执行 结构化事实核验 + 合规审核，并同步 meta / 专用列。"""
    product = db.get(Product, article.product_id)
    if not product:
        return {}, {}
    meta = _j(article.meta_json, {})
    questions = _load_article_questions(db, article)
    raw = {
        "title": article.title or "", "summary": article.summary or "",
        "body": article.body or "", "tags": _j(article.tags_json, []),
        "facts_used": facts_used if facts_used is not None else (meta.get("facts_used") or []),
    }
    check = content_writer.validate_article(product, raw, questions)
    comp = content_writer.compliance_scan(product, raw, check, questions)
    article.fact_check_json = json.dumps(check, ensure_ascii=False)
    article.compliance_json = json.dumps(comp, ensure_ascii=False)
    meta.update({
        "warnings": check["warnings"], "errors": check["errors"], "notes": check["notes"],
        "facts_used": check["facts_used"], "verified_claims": check["verified_claims"],
        "unverified_claims": check["unverified_claims"], "fact_check_passed": check["passed"],
        "compliance": comp, "covered_question_ids": check["covered_question_ids"],
    })
    article.meta_json = json.dumps(meta, ensure_ascii=False)
    return check, comp


def _cancel_article_publications(db: Session, article_id: int, statuses, note: str, now):
    pubs = (db.query(ContentPublication)
            .filter(ContentPublication.article_id == article_id,
                    ContentPublication.status.in_(list(statuses))).all())
    for pub in pubs:
        pub.status = "canceled"
        pub.result_note = note
        pub.finished_at = now
        pm = _j(pub.meta_json, {})
        be = pm.get("browser_execution") if isinstance(pm.get("browser_execution"), dict) else {}
        be.update({"status": "canceled", "finished_at": _iso(now), "note": note})
        pm["browser_execution"] = be
        pub.meta_json = json.dumps(pm, ensure_ascii=False)
    return len(pubs)


def _invalidate_after_product_change(db: Session, product: Product, reason: str):
    """商品基础信息/参数数据变化 → 旧发布任务失效；已通过审核的文章退回待人工审核并重新核验。"""
    now = utcnow()
    arts = db.query(ContentArticle).filter(ContentArticle.product_id == product.id).all()
    for a in arts:
        _cancel_article_publications(db, a.id, ("queued", "draft_saved"),
                                     f"商品数据变更（{reason}），旧发布任务失效", now)
        if a.status == "approved":
            a.status = "pending_review"
            a.approved_version = None
            meta = _j(a.meta_json, {})
            meta["review"] = {"status": "pending_review", "submitted_by": "系统",
                              "submitted_note": f"商品数据变更（{reason}），原审核结果自动失效",
                              "submitted_at": _iso(now)}
            a.meta_json = json.dumps(meta, ensure_ascii=False)
            db.add(ContentReview(article_id=a.id, action="resubmit", reviewer="系统",
                                 note=f"商品数据变更（{reason}），自动重新核验并进入人工审核", created_at=now))
        if a.status in ("approved", "pending_review"):
            _recompute_article_checks(db, a)


# ---------------------------------------------------------------- 商品 CRUD

@app.get("/api/products")
def list_products(status: str = "", q: str = "", db: Session = Depends(get_db)):
    query = db.query(Product).order_by(Product.updated_at.desc(), Product.id.desc())
    if status:
        query = query.filter(Product.status == status)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.filter((Product.name.ilike(like)) | (Product.brand.ilike(like)) | (Product.model.ilike(like)))
    return [product_brief(p) for p in query.all()]


@app.post("/api/products", status_code=201)
def create_product(body: schemas.ProductCreate, db: Session = Depends(get_db)):
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "商品名称不能为空")
    p = Product(
        name=name[:200], brand=(body.brand or "").strip()[:120], model=(body.model or "").strip()[:120],
        category=(body.category or "电风扇").strip()[:60] or "电风扇",
        price=(body.price or "").strip()[:60], release_date=(body.release_date or "").strip()[:60],
        status="draft",
    )
    db.add(p)
    db.flush()
    _upsert_basic_params(db, p, ["name", "brand", "model", "price", "release_date"], source_label="人工录入")
    db.commit()
    db.refresh(p)
    return product_detail(p)


@app.get("/api/products/{pid}")
def get_product(pid: int, db: Session = Depends(get_db)):
    return product_detail(_get_product_or_404(db, pid))


@app.patch("/api/products/{pid}")
def update_product(pid: int, body: schemas.ProductUpdate, db: Session = Depends(get_db)):
    p = _get_product_or_404(db, pid)
    changed = []
    for field in ("name", "brand", "model", "category", "price", "release_date"):
        val = getattr(body, field)
        if val is not None:
            val = val.strip()
            if field == "name" and not val:
                raise HTTPException(400, "商品名称不能为空")
            new_val = val[:200] if field == "name" else val[:120]
            if new_val != (getattr(p, field) or ""):
                setattr(p, field, new_val)
                changed.append(field)
    if changed:
        _upsert_basic_params(db, p, changed, source_label="人工修改")
        # 商品基础数据变化 → 已通过内容原审核失效、旧发布任务取消、重新核验
        if any(f in BASIC_FIELD_MAP for f in changed):
            _invalidate_after_product_change(db, p, "修改基础信息：" + "、".join(changed))
    db.commit()
    db.refresh(p)
    return product_detail(p)


@app.delete("/api/products/{pid}", status_code=204)
def delete_product(pid: int, db: Session = Depends(get_db)):
    p = _get_product_or_404(db, pid)
    db.delete(p)
    db.commit()


# ---------------------------------------------------------------- 参数

@app.post("/api/products/{pid}/params", status_code=201)
def add_param(pid: int, body: schemas.ParamCreate, db: Session = Depends(get_db)):
    p = _get_product_or_404(db, pid)
    key = (body.key or "").strip()
    if not key:
        raise HTTPException(400, "参数名不能为空")
    cat = (body.category or "").strip()
    if cat not in templates.CATEGORIES:
        raise HTTPException(400, f"category 必须是六类之一：{'/'.join(templates.CATEGORIES)}")
    value = (body.value or "").strip()
    if not value:
        raise HTTPException(400, "参数值不能为空")
    source = (body.source or "").strip()
    source_url = (body.source_url or "").strip()
    evidence = (body.evidence_quote or "").strip()
    if not (source or source_url or evidence):
        raise HTTPException(400, "每条参数必须可追溯原始证据：source / source_url / evidence_quote 至少填写一项")
    unit_raw = (body.unit or "").strip()
    raw_unit = (body.raw_unit or unit_raw).strip()
    unit = factlib.normalize_unit(unit_raw) or unit_raw
    prm = ProductParam(
        product_id=p.id, category=cat, key=key[:128], value=value,
        unit=unit[:32], raw_unit=raw_unit[:32], source=source,
        source_url=source_url[:1024], test_conditions=(body.test_conditions or "").strip(),
        evidence_quote=evidence, extract_method="manual",
        verified=False, verify_status="pending", conflict_flag=False, conflict_detail="", version=1,
    )
    db.add(prm)
    db.flush()
    n_conf = _mark_conflicts_for_param_db(db, p, prm)
    _write_param_version(db, prm, "create", "manual", "人工添加参数" + (f"（检测到 {n_conf} 处冲突）" if n_conf else ""))
    db.commit()
    db.refresh(prm)
    return param_dict(prm)


@app.patch("/api/params/{param_id}")
def update_param(param_id: int, body: schemas.ParamUpdate, db: Session = Depends(get_db)):
    prm = db.get(ProductParam, param_id)
    if not prm:
        raise HTTPException(404, "参数不存在")
    product = db.get(Product, prm.product_id)
    changed_fields = []

    def _apply(field, val):
        if val is None:
            return
        val = val.strip()
        if field == "key" and not val:
            raise HTTPException(400, "参数名不能为空")
        if field == "category" and val not in templates.CATEGORIES:
            raise HTTPException(400, "category 非法")
        if field == "value" and not val:
            raise HTTPException(400, "参数值不能为空（清空基础信息请修改商品基础信息字段）")
        cur = getattr(prm, field) or ""
        nv = val[:128] if field == "key" else (val[:32] if field in ("unit", "raw_unit") else val)
        if nv != cur:
            setattr(prm, field, nv)
            changed_fields.append(field)

    for field in ("category", "key", "value", "unit", "raw_unit", "source", "source_url",
                  "test_conditions", "evidence_quote"):
        _apply(field, getattr(body, field))
    if "unit" in changed_fields and body.raw_unit is None and not (prm.raw_unit or "").strip():
        prm.raw_unit = body.unit.strip()
    if "unit" in changed_fields and "raw_unit" not in changed_fields and body.raw_unit is None:
        # 单位改了且未显式给原始单位：同步为原始写法
        prm.raw_unit = (body.unit or "").strip()[:32]
    if "unit" in changed_fields:
        prm.unit = (factlib.normalize_unit(prm.unit or "") or (prm.unit or ""))[:32]

    data_changed = bool(changed_fields)
    if data_changed:
        if not ((prm.source or "").strip() or (prm.source_url or "").strip() or (prm.evidence_quote or "").strip()):
            raise HTTPException(400, "参数必须可追溯原始证据：source / source_url / evidence_quote 至少保留一项")
        prm.version = (prm.version or 1) + 1
        prm.verified = False
        prm.verify_status = "pending"
        prm.conflict_flag = False
        prm.conflict_detail = ""
        prm.extract_method = "manual"
        db.flush()
        n_conf = _mark_conflicts_for_param_db(db, product, prm)
        _write_param_version(db, prm, "update", "manual",
                             f"人工修改字段：{'、'.join(changed_fields)}（核验状态已重置）"
                             + (f"；检测到冲突 {n_conf} 处" if n_conf else ""))
        # 基础信息参数修改 → 反向同步商品字段
        if prm.category == "基础信息" and prm.key in BASIC_FIELD_BY_KEY:
            field = BASIC_FIELD_BY_KEY[prm.key]
            setattr(product, field, prm.value[:200] if field == "name" else prm.value[:120])

    verified_changed = False
    if body.verified is not None:
        want = bool(body.verified)
        if want != bool(prm.verified) or (want and prm.conflict_flag):
            verified_changed = True
            prm.verified = want
            if want:
                prm.verify_status = "verified"
                prm.conflict_flag = False
                prm.conflict_detail = ""
            else:
                prm.verify_status = "conflict" if prm.conflict_flag else "pending"
            _write_param_version(db, prm, "verify", "manual",
                                 "人工确认核验通过" if want else "取消人工核验")

    if data_changed or verified_changed:
        db.flush()
        _invalidate_after_product_change(db, product, "商品参数变更" if data_changed else "参数核验状态变更")
    db.commit()
    db.refresh(prm)
    return param_dict(prm)


@app.delete("/api/params/{param_id}", status_code=204)
def delete_param(param_id: int, db: Session = Depends(get_db)):
    prm = db.get(ProductParam, param_id)
    if not prm:
        raise HTTPException(404, "参数不存在")
    product = db.get(Product, prm.product_id)
    was_verified = bool(prm.verified)
    is_basic = prm.category == "基础信息" and prm.key in BASIC_FIELD_BY_KEY
    _write_param_version(db, prm, "delete", "manual", "人工删除参数")
    if is_basic:
        setattr(product, BASIC_FIELD_BY_KEY[prm.key], "")
    db.delete(prm)
    if was_verified or is_basic:
        db.flush()
        _invalidate_after_product_change(db, product, "删除参数" if not is_basic else "清空基础信息")
    db.commit()


@app.get("/api/params/{param_id}/versions")
def list_param_versions(param_id: int, db: Session = Depends(get_db)):
    rows = (db.query(ProductParamVersion)
            .filter(ProductParamVersion.param_id == param_id)
            .order_by(ProductParamVersion.id.desc()).all())
    return [{
        "id": r.id, "param_id": r.param_id, "product_id": r.product_id, "version": r.version,
        "category": r.category, "key": r.key, "value": r.value, "unit": r.unit, "raw_unit": r.raw_unit,
        "source": r.source, "source_url": r.source_url, "test_conditions": r.test_conditions,
        "evidence_quote": r.evidence_quote, "verify_status": r.verify_status,
        "conflict_flag": bool(r.conflict_flag), "change_type": r.change_type,
        "changed_by": r.changed_by, "change_note": r.change_note,
        "created_at": _iso(r.created_at),
    } for r in rows]


def _conflict_payload(db: Session, p: Product, conflicts: list, persist: bool = True) -> dict:
    if persist:
        db.commit()
    return {
        "product_id": p.id, "total": len(conflicts), "conflicts": conflicts,
        "conflict_params": [param_dict(x) for x in
                            db.query(ProductParam).filter(ProductParam.product_id == p.id,
                                                          ProductParam.conflict_flag.is_(True)).all()],
    }


@app.get("/api/products/{pid}/conflicts")
def list_product_conflicts(pid: int, db: Session = Depends(get_db)):
    """数据冲突检测：同参数同测试条件存在不同值 → 标记冲突并列出。"""
    p = _get_product_or_404(db, pid)
    conflicts = detect_conflicts_for_product_db(db, p)
    return _conflict_payload(db, p, conflicts)


@app.post("/api/products/{pid}/conflicts/detect")
def detect_product_conflicts(pid: int, db: Session = Depends(get_db)):
    p = _get_product_or_404(db, pid)
    conflicts = detect_conflicts_for_product_db(db, p)
    return _conflict_payload(db, p, conflicts)


# ---------------------------------------------------------------- 证据材料

@app.post("/api/products/{pid}/evidence", status_code=201)
def add_evidence(pid: int, body: schemas.EvidenceCreate, db: Session = Depends(get_db)):
    p = _get_product_or_404(db, pid)
    ev = ProductEvidence(
        product_id=p.id, type=(body.type or "其他").strip()[:64],
        title=(body.title or "").strip()[:256], url=(body.url or "").strip()[:1024],
        note=(body.note or "").strip(),
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return {"id": ev.id, "type": ev.type, "title": ev.title, "url": ev.url, "note": ev.note}


@app.delete("/api/evidence/{eid}", status_code=204)
def delete_evidence(eid: int, db: Session = Depends(get_db)):
    ev = db.get(ProductEvidence, eid)
    if not ev:
        raise HTTPException(404, "证明材料不存在")
    db.delete(ev)
    db.commit()


# ---------------------------------------------------------------- 用户问题库（模块二）

@app.post("/api/products/{pid}/questions/generate", status_code=201)
def generate_questions(pid: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    p = _get_product_or_404(db, pid)
    if not p.params:
        raise HTTPException(400, "商品知识库为空，请先补充参数再挖掘问题")
    verified_nonbasic = [x for x in p.params
                         if bool(x.verified) and (x.verify_status or "") != "conflict"
                         and (x.category or "") != "基础信息"]
    if not verified_nonbasic:
        raise HTTPException(400, "商品知识库还没有已核验的非基础参数：问题挖掘只能基于已核验事实，请先核验参数")
    job = CollectionJob(
        product_id=pid, input_type="question_mining", input_value="",
        input_summary=f"问题挖掘：{p.name}"[:500], status="pending",
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    background_tasks.add_task(question_miner.run_mining_job, job.id)
    return {"job_id": job.id, "status": job.status}


@app.get("/api/products/{pid}/questions")
def list_product_questions(pid: int, db: Session = Depends(get_db)):
    _get_product_or_404(db, pid)
    qs = sort_questions(db.query(UserQuestion).filter(UserQuestion.product_id == pid).all())
    dim_counts = {d: 0 for d in question_miner.INTENT_DIMENSIONS}
    for q in qs:
        d = question_miner.effective_dimension(q)
        dim_counts[d] = dim_counts.get(d, 0) + 1
    return {
        "product_id": pid,
        "total": len(qs),
        "key_count": sum(1 for q in qs if q.is_key),
        "dimensions": [{"key": d, "label": question_miner.DIMENSION_LABELS[d],
                        "count": dim_counts.get(d, 0)} for d in question_miner.INTENT_DIMENSIONS],
        "questions": [question_dict(q) for q in qs],
    }


@app.post("/api/products/{pid}/questions", status_code=201)
def add_question(pid: int, body: schemas.QuestionCreate, db: Session = Depends(get_db)):
    _get_product_or_404(db, pid)
    qtext = (body.question or "").strip()
    if not qtext:
        raise HTTPException(400, "问题不能为空")
    intent = (body.intent or "").strip()
    if intent not in templates.QUESTION_INTENTS:
        raise HTTPException(400, f"intent 仅支持：{'/'.join(templates.QUESTION_INTENTS)}")
    dim = (body.intent_dimension or "").strip()
    if dim and dim not in question_miner.INTENT_DIMENSIONS:
        raise HTTPException(400, f"intent_dimension 仅支持：{'/'.join(question_miner.INTENT_DIMENSIONS)}")
    if not dim:
        dim = question_miner.classify_dimension(qtext, intent)
    funnel = (body.funnel_stage or "").strip()
    if funnel and funnel not in question_miner.FUNNEL_STAGES:
        raise HTTPException(400, f"funnel_stage 仅支持：{'/'.join(question_miner.FUNNEL_STAGES)}")
    if not funnel:
        funnel = question_miner.DIMENSION_DEFAULT_FUNNEL.get(dim, "awareness")
    elements = body.intent_elements if isinstance(body.intent_elements, dict) else question_miner.extract_intent_elements(qtext)
    is_key = bool(body.is_key)
    if is_key:
        _ensure_key_capacity(db, pid)
    q = UserQuestion(
        product_id=pid, intent=intent, question=qtext[:300],
        advantage=(body.advantage or "").strip()[:300], rationale=(body.rationale or "").strip()[:300],
        priority=max(0, min(100, int(body.priority or 60))), is_key=is_key, source="manual",
        intent_dimension=dim, intent_elements_json=json.dumps(elements, ensure_ascii=False),
        content_form=question_miner.DIMENSION_CONTENT_FORMS.get(dim, ""),
        channel_suggestion=question_miner.DIMENSION_CHANNELS.get(dim, ""),
        funnel_stage=funnel,
    )
    db.add(q)
    db.commit()
    db.refresh(q)
    return question_dict(q)


@app.patch("/api/questions/{qid}")
def update_question(qid: int, body: schemas.QuestionUpdate, db: Session = Depends(get_db)):
    q = db.get(UserQuestion, qid)
    if not q:
        raise HTTPException(404, "问题不存在")
    if body.intent is not None:
        if body.intent.strip() not in templates.QUESTION_INTENTS:
            raise HTTPException(400, f"intent 仅支持：{'/'.join(templates.QUESTION_INTENTS)}")
        q.intent = body.intent.strip()
    if body.question is not None:
        t = body.question.strip()
        if not t:
            raise HTTPException(400, "问题不能为空")
        q.question = t[:300]
    if body.intent_dimension is not None:
        dim = (body.intent_dimension or "").strip()
        if dim and dim not in question_miner.INTENT_DIMENSIONS:
            raise HTTPException(400, f"intent_dimension 仅支持：{'/'.join(question_miner.INTENT_DIMENSIONS)}")
        q.intent_dimension = dim or question_miner.classify_dimension(q.question, q.intent)
        q.content_form = question_miner.DIMENSION_CONTENT_FORMS.get(q.intent_dimension, "")
        q.channel_suggestion = question_miner.DIMENSION_CHANNELS.get(q.intent_dimension, "")
    if body.intent_elements is not None:
        q.intent_elements_json = json.dumps(body.intent_elements if isinstance(body.intent_elements, dict) else {}, ensure_ascii=False)
    if body.funnel_stage is not None:
        fs = (body.funnel_stage or "").strip()
        if fs and fs not in question_miner.FUNNEL_STAGES:
            raise HTTPException(400, f"funnel_stage 仅支持：{'/'.join(question_miner.FUNNEL_STAGES)}")
        q.funnel_stage = fs or question_miner.DIMENSION_DEFAULT_FUNNEL.get(question_miner.effective_dimension(q), "awareness")
    if body.advantage is not None:
        q.advantage = body.advantage.strip()[:300]
    if body.rationale is not None:
        q.rationale = body.rationale.strip()[:300]
    if body.priority is not None:
        q.priority = max(0, min(100, int(body.priority)))
    if body.is_key is not None:
        if body.is_key and not q.is_key:
            _ensure_key_capacity(db, q.product_id)
        q.is_key = bool(body.is_key)
    db.commit()
    db.refresh(q)
    return question_dict(q)


@app.delete("/api/questions/{qid}", status_code=204)
def delete_question(qid: int, db: Session = Depends(get_db)):
    q = db.get(UserQuestion, qid)
    if not q:
        raise HTTPException(404, "问题不存在")
    db.delete(q)
    db.commit()


@app.delete("/api/products/{pid}/questions", status_code=204)
def clear_product_questions(pid: int, db: Session = Depends(get_db)):
    _get_product_or_404(db, pid)
    db.query(UserQuestion).filter(UserQuestion.product_id == pid).delete(synchronize_session=False)
    db.commit()


@app.get("/api/questions")
def list_all_questions(intent: str = "", key_only: bool = False, product_id: str = "",
                       dimension: str = "", db: Session = Depends(get_db)):
    query = db.query(UserQuestion, Product.name).join(Product, UserQuestion.product_id == Product.id)
    if intent:
        query = query.filter(UserQuestion.intent == intent)
    if key_only:
        query = query.filter(UserQuestion.is_key.is_(True))
    if product_id.strip().isdigit():
        query = query.filter(UserQuestion.product_id == int(product_id))
    if dimension:
        if dimension not in question_miner.INTENT_DIMENSIONS:
            raise HTTPException(400, f"dimension 仅支持：{'/'.join(question_miner.INTENT_DIMENSIONS)}")
        query = query.filter(func.coalesce(UserQuestion.intent_dimension, "") == dimension)
    rows = query.all()
    qs = [question_dict(q, name) for q, name in rows]
    qs.sort(key=lambda d: (d["product_id"], 0 if d["is_key"] else 1,
                           _INTENT_ORDER.get(d["intent"], 99), -d["priority"], d["id"]))
    return qs


# ---------------------------------------------------------------- 信源库（v0.8：自有/第三方/UGC 信源结构）

def _source_stats(db: Session, product_id: int, sources: list) -> tuple:
    """计算每个信源的 AI 引用次数（citations 匹配）与最近收录状态。"""
    runs = db.query(AiAnalysisRun).filter(AiAnalysisRun.product_id == product_id).all()
    monitors = (db.query(IndexMonitorRecord)
                .filter(IndexMonitorRecord.product_id == product_id)
                .order_by(IndexMonitorRecord.checked_at.asc(), IndexMonitorRecord.id.asc()).all())
    out = []
    for s in sources:
        cited = 0
        for r in runs:
            cits = _j(r.citations_json, []) or []
            if s.url:
                if geo_strategy.run_cited_urls(cits, [s.url]):
                    cited += 1
            elif s.domain:
                d = s.domain.lower()
                if any(d in str(c.get("url") or "").lower() or d in str(c.get("site") or "").lower()
                       for c in cits if isinstance(c, dict)):
                    cited += 1
        st = "unmonitored"
        for m in monitors:
            if s.publication_id and m.publication_id == s.publication_id:
                st = m.index_status or "unknown"
            elif s.url and (m.url or "").strip() and geo_strategy._url_match(m.url.strip(), s.url):
                st = m.index_status or "unknown"
        out.append((cited, st))
    return out, runs


def source_dict(s: GeoSource, cited: int = 0, index_status: str = "unmonitored") -> dict:
    return {
        "id": s.id, "product_id": s.product_id,
        "source_type": s.source_type or "third_party",
        "source_type_label": source_registry.TYPE_LABELS.get(s.source_type, s.source_type or ""),
        "source_kind": s.source_kind or "other",
        "source_kind_label": source_registry.KIND_LABELS.get(s.source_kind, s.source_kind or ""),
        "platform": s.platform or "", "domain": s.domain or "",
        "name": s.name or "", "url": s.url or "",
        "status": s.status or "planned",
        "status_label": source_registry.STATUS_LABELS.get(s.status, s.status or ""),
        "target_question_ids": _j(s.target_question_ids_json, []),
        "article_id": s.article_id, "publication_id": s.publication_id,
        "owner": s.owner or "", "notes": s.notes or "",
        "cited_count": int(cited), "index_status": index_status,
        "last_checked_at": _iso(s.last_checked_at),
        "created_at": _iso(s.created_at), "updated_at": _iso(s.updated_at),
    }


def _validate_source_fields(source_type=None, source_kind=None, status=None):
    if source_type is not None and source_type not in source_registry.SOURCE_TYPES:
        raise HTTPException(400, f"source_type 仅支持：{'/'.join(source_registry.SOURCE_TYPES)}")
    if source_kind is not None and source_kind not in source_registry.SOURCE_KINDS:
        raise HTTPException(400, f"source_kind 仅支持：{'/'.join(source_registry.SOURCE_KINDS)}")
    if status is not None and status not in source_registry.SOURCE_STATUSES:
        raise HTTPException(400, f"status 仅支持：{'/'.join(source_registry.SOURCE_STATUSES)}")


@app.get("/api/products/{pid}/sources")
def list_sources(pid: int, source_type: str = "", status: str = "", db: Session = Depends(get_db)):
    _get_product_or_404(db, pid)
    _validate_source_fields(source_type=source_type or None, status=status or None)
    all_rows = db.query(GeoSource).filter(GeoSource.product_id == pid).all()
    query = db.query(GeoSource).filter(GeoSource.product_id == pid)
    if source_type:
        query = query.filter(GeoSource.source_type == source_type)
    if status:
        query = query.filter(GeoSource.status == status)
    rows = query.order_by(GeoSource.id.desc()).all()
    stats, _runs = _source_stats(db, pid, rows)
    by_type = {t: 0 for t in source_registry.SOURCE_TYPES}
    by_status = {s: 0 for s in source_registry.SOURCE_STATUSES}
    for r in all_rows:
        by_type[r.source_type] = by_type.get(r.source_type, 0) + 1
        by_status[r.status] = by_status.get(r.status, 0) + 1
    return {
        "product_id": pid, "total": len(all_rows),
        "summary": {"by_type": by_type, "by_status": by_status},
        "sources": [source_dict(r, *stats[i]) for i, r in enumerate(rows)],
        "filter": {"source_type": source_type, "status": status},
    }


@app.post("/api/products/{pid}/sources", status_code=201)
def add_source(pid: int, body: schemas.SourceCreate, db: Session = Depends(get_db)):
    _get_product_or_404(db, pid)
    _validate_source_fields(body.source_type, body.source_kind, body.status)
    url = (body.url or "").strip()[:1024]
    domain = source_registry.derive_domain(url)
    name = (body.name or "").strip()[:256] or domain or url[:80]
    qids = body.target_question_ids if isinstance(body.target_question_ids, list) else []
    s = GeoSource(
        product_id=pid, source_type=body.source_type or "third_party",
        source_kind=body.source_kind or "other", platform=(body.platform or "").strip()[:64],
        domain=domain, name=name, url=url, status=body.status or "planned",
        target_question_ids_json=json.dumps([int(x) for x in qids if str(x).isdigit()], ensure_ascii=False),
        article_id=body.article_id, publication_id=body.publication_id,
        owner=(body.owner or "").strip()[:64], notes=(body.notes or "").strip(),
    )
    db.add(s)
    db.commit()
    db.refresh(s)
    stats, _ = _source_stats(db, pid, [s])
    return source_dict(s, *stats[0])


@app.patch("/api/sources/{sid}")
def update_source(sid: int, body: schemas.SourceUpdate, db: Session = Depends(get_db)):
    s = db.get(GeoSource, sid)
    if not s:
        raise HTTPException(404, "信源不存在")
    _validate_source_fields(body.source_type, body.source_kind, body.status)
    if body.source_type is not None:
        s.source_type = body.source_type
    if body.source_kind is not None:
        s.source_kind = body.source_kind
    if body.platform is not None:
        s.platform = body.platform.strip()[:64]
    if body.name is not None:
        s.name = body.name.strip()[:256]
    if body.url is not None:
        s.url = body.url.strip()[:1024]
        s.domain = source_registry.derive_domain(s.url)
    if body.status is not None:
        s.status = body.status
        if body.status in ("indexed", "cited"):
            s.last_checked_at = utcnow()
    if body.notes is not None:
        s.notes = body.notes.strip()
    if body.owner is not None:
        s.owner = body.owner.strip()[:64]
    if body.target_question_ids is not None:
        s.target_question_ids_json = json.dumps([int(x) for x in body.target_question_ids if str(x).isdigit()], ensure_ascii=False)
    if body.article_id is not None:
        s.article_id = body.article_id
    if body.publication_id is not None:
        s.publication_id = body.publication_id
    s.updated_at = utcnow()
    db.commit()
    db.refresh(s)
    stats, _ = _source_stats(db, s.product_id, [s])
    return source_dict(s, *stats[0])


@app.delete("/api/sources/{sid}", status_code=204)
def delete_source(sid: int, db: Session = Depends(get_db)):
    s = db.get(GeoSource, sid)
    if not s:
        raise HTTPException(404, "信源不存在")
    db.delete(s)
    db.commit()


@app.post("/api/products/{pid}/sources/discover-from-citations")
def discover_sources_from_citations(pid: int, db: Session = Depends(get_db)):
    """从 AI 回答的引用列表发现第三方/平台候选信源，按域名聚合去重，写入 planned 状态信源库。"""
    _get_product_or_404(db, pid)
    runs = (db.query(AiAnalysisRun).filter(AiAnalysisRun.product_id == pid)
            .order_by(AiAnalysisRun.created_at.asc(), AiAnalysisRun.id.asc()).all())
    candidates = source_registry.collect_citation_candidates(runs)
    existing = db.query(GeoSource).filter(GeoSource.product_id == pid).all()
    have_domains = {(x.domain or "").lower() for x in existing if x.domain}
    have_urls = {x.url for x in existing if x.url}
    pub_urls = [p.url for p in (db.query(ContentPublication)
                .join(ContentArticle, ContentPublication.article_id == ContentArticle.id)
                .filter(ContentArticle.product_id == pid, ContentPublication.status == "published").all())
                if p.url and p.url.strip()]
    created, skipped = [], 0
    for c in candidates:
        dom = (c.get("domain") or "").lower()
        url = c.get("url") or ""
        if dom in have_domains or (url and url in have_urls):
            skipped += 1
            continue
        if url and any(geo_strategy._url_match(url, pu) for pu in pub_urls):
            skipped += 1   # 我方已发布内容，已有发布/收录链路跟踪
            continue
        stype, kind, platform = source_registry.classify_domain(dom, url, c.get("site") or "", " ".join(c.get("titles") or []))
        titles = "；".join((c.get("titles") or [])[:2])
        notes = f"来自 AI 引用 {c.get('count', 0)} 次" + (f"；标题：{titles}" if titles else "")
        s = GeoSource(product_id=pid, source_type=stype, source_kind=kind, platform=platform,
                      domain=dom, name=c.get("site") or dom, url=url, status="planned", notes=notes[:1000])
        db.add(s)
        db.flush()
        created.append(s)
        have_domains.add(dom)
        if url:
            have_urls.add(url)
    db.commit()
    return {"total_candidates": len(candidates), "created": len(created), "skipped": skipped,
            "sources": [source_dict(s) for s in created]}


@app.post("/api/products/{pid}/sources/official-fixpack")
def official_fixpack(pid: int, body: schemas.OfficialFixpackRequest, db: Session = Depends(get_db)):
    """生成官方页 GEO 修复包（robots/llms.txt/JSON-LD/页面大纲/FAQ/检查清单），仅基于已核验事实。"""
    p = _get_product_or_404(db, pid)
    qs = [q for q in db.query(UserQuestion).filter(UserQuestion.product_id == pid, UserQuestion.is_key.is_(True)).all()]
    return source_registry.build_official_fixpack(p, qs, official_url=(body.url or "").strip())


# ---------------------------------------------------------------- AI 推荐分析（模块三）

def _j(s, default):
    try:
        return json.loads(s) if s else default
    except Exception:
        return default


def ai_run_dict(r: AiAnalysisRun) -> dict:
    return {
        "id": r.id, "product_id": r.product_id, "engine": r.engine,
        "question": r.question_text, "question_id": r.question_id,
        "phase": r.phase or "baseline", "test_batch": r.test_batch or "",
        "sample_index": int(getattr(r, "sample_index", 1) or 1), "source": r.source or "browser",
        "answer": r.answer_text,
        "search_enabled": bool(r.search_enabled),
        "recommendations": _j(r.recommendations_json, []),
        "why": _j(r.why_json, []),
        "citations": _j(r.citations_json, []),
        "evidence": _j(r.evidence_json, []),
        "brands": _j(r.brands_json, []),
        "our_mentioned": bool(r.our_mentioned),
        "our_comment": r.our_comment or "",
        "missing_info": _j(r.missing_info_json, []),
        "brand_mentioned": bool(r.brand_mentioned),
        "model_mentioned": bool(r.model_mentioned),
        "positive_recommendation": bool(r.positive_recommendation),
        "negative_mentioned": bool(r.negative_mentioned),
        "first_recommendation": bool(r.first_recommendation),
        "official_cited": bool(r.official_cited),
        "content_cited": bool(r.content_cited),
        "param_accuracy": r.param_accuracy,
        "metrics": _j(r.metrics_json, {}),
        "created_at": _iso(r.created_at),
    }


def _parse_citations_text(text: str) -> list:
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.replace("\t", "|").split("|")]
        parts += [""] * (4 - len(parts))
        site, title, url, note = parts[0][:80], parts[1][:300], parts[2][:1024], parts[3][:400]
        if not (site or title or url):
            continue
        if not site and url:
            try:
                site = urlparse(url).netloc
            except Exception:
                site = ""
        out.append({"site": site, "title": title, "url": url, "note": note})
    return out


def _norm_question(s: str) -> str:
    import re as _re
    return _re.sub(r"[\s，。？！、,.?!：:；;（）()「」“”\"'\-—…·]", "", str(s or "")).lower()


@app.post("/api/ai-analysis/runs", status_code=201)
def create_ai_run(body: schemas.AiRunCreate, db: Session = Depends(get_db)):
    engine = (body.engine or "").strip()
    question = (body.question or "").strip()
    answer = (body.answer or "").strip()
    if not engine:
        raise HTTPException(400, "engine 不能为空")
    if not question or not answer:
        raise HTTPException(400, "问题和 AI 回答全文不能为空")
    product = db.get(Product, body.product_id) if body.product_id else None
    citations_in = _parse_citations_text(body.citations)

    # 关联问题库问题（显式 question_id 或按问题文本模糊匹配）
    qid = int(body.question_id) if body.question_id else None
    qs = db.query(UserQuestion).filter(UserQuestion.product_id == product.id).all() if product else []
    qids = {q.id for q in qs}
    if qid and qid not in qids:
        qid = None
    if qid is None and qs:
        nq = _norm_question(question)
        for q in qs:
            qn = _norm_question(q.question)
            if qn and (qn == nq or qn in nq or nq in qn):
                qid = q.id
                break

    # 阶段：显式指定，否则按是否已有发布记录自动判定
    phase = (body.phase or "").strip().lower()
    if phase not in ("baseline", "post", "adhoc"):
        phase = "baseline"
        if product:
            has_pub = (db.query(ContentPublication)
                       .join(ContentArticle, ContentPublication.article_id == ContentArticle.id)
                       .filter(ContentArticle.product_id == product.id,
                               ContentPublication.status == "published").first())
            if has_pub:
                phase = "post"

    analysis = ai_analyzer.analyze(engine, question, answer, citations_in, product)
    citations_clean = analysis.get("citations") or []
    metrics = analysis.get("metrics") or {}
    # 我方已发布内容是否被引用
    content_cited = False
    if product:
        pub_urls = [p.url for p in (db.query(ContentPublication)
                                    .join(ContentArticle, ContentPublication.article_id == ContentArticle.id)
                                    .filter(ContentArticle.product_id == product.id,
                                            ContentPublication.status == "published").all())
                    if p.url and p.url.strip()]
        content_cited = bool(geo_strategy.run_cited_urls(citations_clean, pub_urls))
    metrics["content_cited"] = content_cited
    analysis["metrics"] = metrics
    brands = analysis.get("brands") or sorted({r["brand"] for r in analysis["recommendations"] if r.get("brand")})
    source = (body.source or "browser").strip().lower()
    if source not in ("browser", "api", "manual", "sampler"):
        source = "browser"
    sample_index = max(1, min(99, int(body.sample_index or 1)))
    search_enabled = bool(body.search_enabled) if body.search_enabled is not None else True
    run = AiAnalysisRun(
        product_id=product.id if product else None,
        question_text=question[:2000], engine=engine[:32], search_enabled=search_enabled,
        question_id=qid, phase=phase, test_batch=(body.test_batch or "").strip()[:64],
        sample_index=sample_index,
        answer_text=answer,
        recommendations_json=json.dumps(analysis["recommendations"], ensure_ascii=False),
        why_json=json.dumps(analysis["why"], ensure_ascii=False),
        citations_json=json.dumps(citations_clean, ensure_ascii=False),
        evidence_json=json.dumps(analysis["evidence"], ensure_ascii=False),
        brands_json=json.dumps(brands, ensure_ascii=False),
        our_mentioned=bool(metrics.get("model_mentioned")),
        our_comment=analysis.get("our_comment") or "",
        missing_info_json=json.dumps(analysis["missing_info"], ensure_ascii=False),
        analysis_json=json.dumps(analysis, ensure_ascii=False),
        source=source,
        brand_mentioned=bool(metrics.get("brand_mentioned")),
        model_mentioned=bool(metrics.get("model_mentioned")),
        positive_recommendation=bool(metrics.get("positive_recommendation")),
        negative_mentioned=bool(metrics.get("negative_mentioned")),
        first_recommendation=bool(metrics.get("first_recommendation")),
        official_cited=bool(metrics.get("official_cited")),
        content_cited=content_cited,
        param_accuracy=metrics.get("param_accuracy"),
        metrics_json=json.dumps(metrics, ensure_ascii=False),
    )
    db.add(run)
    db.flush()
    if product:
        geo_strategy.sync_gap_tasks(db, product.id)
    db.commit()
    db.refresh(run)
    return ai_run_dict(run)


@app.get("/api/ai-analysis/runs")
def list_ai_runs(product_id: str = "", engine: str = "", phase: str = "", db: Session = Depends(get_db)):
    query = db.query(AiAnalysisRun).order_by(AiAnalysisRun.id.desc())
    if product_id.strip().isdigit():
        query = query.filter(AiAnalysisRun.product_id == int(product_id))
    if engine:
        query = query.filter(AiAnalysisRun.engine == engine)
    if phase:
        query = query.filter(AiAnalysisRun.phase == phase)
    return [ai_run_dict(r) for r in query.limit(200).all()]


@app.get("/api/ai-analysis/summary")
def ai_summary(product_id: str = "", engine: str = "", db: Session = Depends(get_db)):
    query = db.query(AiAnalysisRun)
    if product_id.strip().isdigit():
        query = query.filter(AiAnalysisRun.product_id == int(product_id))
    if engine:
        query = query.filter(AiAnalysisRun.engine == engine)
    runs = query.all()
    engines, brand_c, model_c, site_c, missing_c = {}, {}, {}, {}, {}
    mentioned = 0
    cnt = {k: 0 for k in ("brand_mentioned", "model_mentioned", "positive_recommendation",
                          "negative_mentioned", "first_recommendation", "official_cited", "content_cited")}
    pc_total = pc_ok = 0
    for r in runs:
        engines[r.engine] = engines.get(r.engine, 0) + 1
        if r.our_mentioned:
            mentioned += 1
        m = _j(r.metrics_json, {}) or {}
        cnt["brand_mentioned"] += 1 if m.get("brand_mentioned", r.brand_mentioned) else 0
        cnt["model_mentioned"] += 1 if m.get("model_mentioned", r.model_mentioned) else 0
        cnt["positive_recommendation"] += 1 if m.get("positive_recommendation", r.positive_recommendation) else 0
        cnt["negative_mentioned"] += 1 if m.get("negative_mentioned", r.negative_mentioned) else 0
        cnt["first_recommendation"] += 1 if m.get("first_recommendation", r.first_recommendation) else 0
        cnt["official_cited"] += 1 if m.get("official_cited", r.official_cited) else 0
        cnt["content_cited"] += 1 if m.get("content_cited", r.content_cited) else 0
        pc_total += int(m.get("param_claims_total") or 0)
        pc_ok += int(m.get("param_claims_correct") or 0)
        for b in _j(r.brands_json, []):
            if b:
                brand_c[b] = brand_c.get(b, 0) + 1
        for rec in _j(r.recommendations_json, []):
            name = " ".join(x for x in (rec.get("brand", ""), rec.get("model", "")) if x).strip()
            if name:
                model_c[name] = model_c.get(name, 0) + 1
        for c in _j(r.citations_json, []):
            site = (c.get("site") or "").strip()
            if not site and c.get("url"):
                try:
                    site = urlparse(c["url"]).netloc
                except Exception:
                    site = ""
            if site:
                site_c[site] = site_c.get(site, 0) + 1
        for m_ in _j(r.missing_info_json, []):
            key = m_[:60]
            if key:
                missing_c[key] = missing_c.get(key, 0) + 1

    n = len(runs)

    def top(counter, n_=12):
        return sorted(({"name": k, "count": v} for k, v in counter.items()), key=lambda x: -x["count"])[:n_]

    def rate(k):
        return round(cnt[k] / n, 4) if n else None

    return {
        "runs_total": n,
        "valid_sample": n,
        "valid_sample_note": "有效样本 = 当前筛选条件下的 AI 分析记录条数（每条是一次独立提问回答）",
        "engines": engines,
        "our_mentioned": mentioned,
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
        "counts": {
            "brand_mentioned": cnt["brand_mentioned"], "model_mentioned": cnt["model_mentioned"],
            "positive_recommendation": cnt["positive_recommendation"],
            "negative_mentioned": cnt["negative_mentioned"],
            "first_recommendation": cnt["first_recommendation"],
            "official_cited": cnt["official_cited"], "content_cited": cnt["content_cited"],
            "param_claims_total": pc_total, "param_claims_correct": pc_ok,
        },
        "metric_definitions": effect_monitor.METRIC_DEFS,
        "brands_top": top(brand_c),
        "models_top": top(model_c),
        "sites_top": top(site_c),
        "missing_top": top(missing_c),
    }


@app.delete("/api/ai-analysis/runs/{rid}", status_code=204)
def delete_ai_run(rid: int, db: Session = Depends(get_db)):
    r = db.get(AiAnalysisRun, rid)
    if not r:
        raise HTTPException(404, "分析记录不存在")
    db.delete(r)
    db.commit()


# ---------------------------------------------------------------- 内容生产（模块四：主Agent编排子Agent → 人工审核）

REVIEW_ACTION_LABELS = {
    "submit": "提交审核", "approve": "审核通过", "reject": "驳回", "resubmit": "重新提交审核",
}


def review_dict(r: ContentReview) -> dict:
    return {
        "id": r.id, "article_id": r.article_id, "action": r.action,
        "action_label": REVIEW_ACTION_LABELS.get(r.action, r.action),
        "reviewer": r.reviewer or "", "note": r.note or "", "created_at": _iso(r.created_at),
    }


def article_dict(a: ContentArticle, product_name: str = "") -> dict:
    reviews = sorted(list(a.reviews or []), key=lambda r: r.id or 0, reverse=True)
    meta = _j(a.meta_json, {})
    d = {
        "id": a.id, "product_id": a.product_id, "product_name": product_name or "",
        "persona": a.persona, "persona_label": a.persona_label or "",
        "platform": a.platform, "platform_label": a.platform_label or "",
        "title": a.title or "", "body": a.body or "",
        "tags": _j(a.tags_json, []), "summary": a.summary or "",
        "word_count": a.word_count or 0, "source": a.source or "llm",
        "status": a.status or "pending_review",
        "version": int(a.version or 1), "approved_version": a.approved_version,
        "intent_dimension": meta.get("intent_dimension", ""),
        "intent_dimension_label": meta.get("intent_dimension_label", ""),
        "content_form": meta.get("content_form", ""),
        "channel_suggestion": meta.get("channel_suggestion", ""),
        "fact_check": _j(a.fact_check_json, {}), "compliance": _j(a.compliance_json, {}),
        "meta": meta,
        "reviews": [review_dict(r) for r in reviews],
        "created_at": _iso(a.created_at), "updated_at": _iso(a.updated_at),
    }
    return d


def _get_article_or_404(db: Session, aid: int) -> ContentArticle:
    a = db.get(ContentArticle, aid)
    if not a:
        raise HTTPException(404, "文章不存在")
    return a


def _set_review_meta(a: ContentArticle, status: str, reviewer: str, note: str, now):
    meta = _j(a.meta_json, {})
    meta["review"] = {"status": status, "reviewer": reviewer, "note": note, "reviewed_at": _iso(now)}
    hr = meta.get("human_review") if isinstance(meta.get("human_review"), dict) else {}
    hr.update({"status": status, "reviewer": reviewer, "review_note": note, "reviewed_at": _iso(now)})
    meta["human_review"] = hr
    a.meta_json = json.dumps(meta, ensure_ascii=False)


def _enter_review_queue(db: Session, a: ContentArticle, reviewer: str, note: str, action: str = "resubmit"):
    """把文章重新送入「待人工审核」队列并记录审核流水。"""
    now = utcnow()
    a.status = "pending_review"
    rec = ContentReview(article_id=a.id, action=action, reviewer=reviewer, note=note, created_at=now)
    db.add(rec)
    meta = _j(a.meta_json, {})
    meta["review"] = {"status": "pending_review", "submitted_by": reviewer, "submitted_note": note, "submitted_at": _iso(now)}
    hr = meta.get("human_review") if isinstance(meta.get("human_review"), dict) else {}
    hr.update({"status": "pending_review", "submitted_by": reviewer, "submitted_at": _iso(now)})
    meta["human_review"] = hr
    a.meta_json = json.dumps(meta, ensure_ascii=False)
    return rec


@app.get("/api/content/recommend")
def content_recommend(persona: str = "general", custom_persona: str = "", product_id: str = "",
                      dimension: str = "",
                      db: Session = Depends(get_db)):
    """人群 + 历史信号 → 平台推荐（v0.7：AI 引用/历史被引/收录/效果；冷启动回退原顺位规则）。"""
    if persona != "custom" and persona not in templates.PERSONA_MAP:
        raise HTTPException(400, f"persona 仅支持：{'/'.join(templates.PERSONA_MAP)} / custom")
    if persona == "custom" and not custom_persona.strip():
        raise HTTPException(400, "自定义人群请填写 custom_persona 描述")
    signals = None
    dim = (dimension or "").strip()
    if dim and dim not in question_miner.INTENT_DIMENSIONS:
        raise HTTPException(400, f"dimension 仅支持：{'/'.join(question_miner.INTENT_DIMENSIONS)}")
    if product_id.strip().isdigit():
        pid = int(product_id)
        signals = geo_strategy.platform_signals(db, pid)
        if not dim:
            key_qs = (db.query(UserQuestion)
                      .filter(UserQuestion.product_id == pid, UserQuestion.is_key.is_(True)).all())
            dim = question_miner.dominant_dimension(key_qs) if key_qs else ""
    return content_writer.recommend_platforms(persona, custom_persona, signals=signals, dimension=dim)


@app.post("/api/products/{pid}/content/generate", status_code=201)
def generate_content(
    pid: int, body: schemas.ContentGenerateRequest, background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    p = _get_product_or_404(db, pid)
    if not any((x.category or "") != "基础信息" for x in p.params):
        raise HTTPException(400, "商品知识库只有基础信息，请先补充技术参数 / 功能等参数再生成文章")
    verified_nonbasic = [x for x in p.params
                         if bool(x.verified) and (x.verify_status or "") != "conflict"
                         and (x.category or "") != "基础信息"]
    if not verified_nonbasic:
        raise HTTPException(400, "知识库还没有已核验的非基础参数：正式内容生成只能使用已核验的商品事实，请先在商品详情页人工核验参数")
    persona = (body.persona or "general").strip()
    custom = (body.custom_persona or "").strip()
    if persona == "custom":
        if not custom:
            raise HTTPException(400, "自定义人群请填写人群描述")
        plabel = custom[:40]
    elif persona in templates.PERSONA_MAP:
        plabel = templates.PERSONA_MAP[persona]["name"]
    else:
        raise HTTPException(400, f"persona 仅支持：{'/'.join(templates.PERSONA_MAP)} / custom")

    platform = (body.platform or "").strip()
    platform_auto = False
    resolved_platform = platform
    if platform:
        if platform not in templates.PLATFORM_MAP:
            raise HTTPException(400, f"platform 仅支持：{'/'.join(templates.PLATFORM_MAP)}")
        plat_label = templates.PLATFORM_MAP[platform]["name"]
    else:
        signals = geo_strategy.platform_signals(db, p.id)
        rec = content_writer.recommend_platforms(persona, custom, signals=signals)
        platform_auto = True
        recs = rec.get("recommendations") or []
        enabled = [r for r in recs if not r.get("disabled")]
        top = (rec.get("top") if rec.get("top") and not rec.get("top").get("disabled")
               else (enabled[0] if enabled else (rec.get("top") or {})))
        resolved_platform = top.get("key") or "xiaohongshu"
        plat_label = templates.PLATFORM_MAP.get(resolved_platform, {}).get("name", resolved_platform) + "（自动匹配）"

    opts = {
        "persona": persona, "custom_persona": custom, "platform": platform,
        "question_ids": [int(x) for x in (body.question_ids or [])],
        "extra": (body.extra or "").strip()[:500],
    }
    job = CollectionJob(
        product_id=p.id, input_type="content_writing",
        input_value=json.dumps(opts, ensure_ascii=False),
        input_summary=f"内容生成：{p.name} × {plabel} → {plat_label}"[:500],
        status="pending",
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    background_tasks.add_task(orchestrator.run_content_job, job.id)
    return {
        "job_id": job.id, "status": job.status,
        "persona": persona, "persona_label": plabel,
        "platform": resolved_platform,
        "platform_label": plat_label, "platform_auto": platform_auto,
        "orchestrator": skills.ORCHESTRATOR,
        "subagents": [a["name"] for a in skills.AGENTS],
        "human_review_required": True,
    }


BATCH_DEFAULT_PERSONAS = ["value_buyer", "student", "senior"]
BATCH_DEFAULT_PLATFORMS = ["zhihu", "toutiao", "smzdm"]   # 图文主力平台；其余可用平台由用户主动勾选


def _batch_default_platforms():
    return [k for k in BATCH_DEFAULT_PLATFORMS
            if k in templates.PLATFORM_MAP and k in publish_orchestrator.PUBLISH_PLAYBOOKS
            and not publish_orchestrator.platform_disabled_reason(k)]


def _run_batch_jobs(job_ids: list):
    """批量生成后台执行器：PostgreSQL 下并发（各 job 独立 Session）；SQLite（测试）顺序执行避免写锁。"""
    from concurrent.futures import ThreadPoolExecutor
    if len(job_ids) <= 1 or str(engine.url).startswith("sqlite"):
        for jid in job_ids:
            orchestrator.run_content_job(jid)
        return
    workers = max(1, min(int(os.getenv("CONTENT_BATCH_WORKERS", "3")), len(job_ids)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(orchestrator.run_content_job, job_ids))


@app.post("/api/products/{pid}/content/generate-batch", status_code=201)
def generate_content_batch(
    pid: int, body: schemas.ContentBatchGenerateRequest, background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """批量内容生成（一次生成多篇）：按「人群 × 平台」矩阵排队，每篇独立走完整 Agent 链路 + 事实核验 + 待人工审核。"""
    p = _get_product_or_404(db, pid)
    if not any((x.category or "") != "基础信息" for x in p.params):
        raise HTTPException(400, "商品知识库只有基础信息，请先补充技术参数 / 功能等参数再生成文章")
    verified_nonbasic = [x for x in p.params
                         if bool(x.verified) and (x.verify_status or "") != "conflict"
                         and (x.category or "") != "基础信息"]
    if not verified_nonbasic:
        raise HTTPException(400, "知识库还没有已核验的非基础参数：正式内容生成只能使用已核验的商品事实，请先在商品详情页人工核验参数")
    custom = (body.custom_persona or "").strip()
    limit = max(1, min(12, int(body.max_articles or 12)))

    pairs = []
    if body.combos:
        for c in body.combos:
            if not isinstance(c, dict):
                raise HTTPException(400, "combos 必须是 [{persona, platform}] 列表")
            pairs.append((str(c.get("persona") or "general").strip(), str(c.get("platform") or "").strip()))
    else:
        personas = [str(x).strip() for x in (body.personas if body.personas is not None else BATCH_DEFAULT_PERSONAS)
                    if str(x).strip()]
        platforms = ([str(x).strip() for x in body.platforms if str(x).strip()]
                     if body.platforms is not None else _batch_default_platforms())
        if not personas:
            raise HTTPException(400, "至少选择一个人群")
        if not platforms:
            raise HTTPException(400, "至少选择一个平台")
        pairs = [(ps, pf) for ps in personas for pf in platforms]

    seen, combos = set(), []
    for persona, platform in pairs:
        if persona == "custom":
            if not custom:
                raise HTTPException(400, "自定义人群请填写 custom_persona 描述")
            plabel = custom[:40]
        elif persona in templates.PERSONA_MAP:
            plabel = templates.PERSONA_MAP[persona]["name"]
        else:
            raise HTTPException(400, f"persona 仅支持：{'/'.join(templates.PERSONA_MAP)} / custom")
        if platform:
            if platform not in templates.PLATFORM_MAP:
                raise HTTPException(400, f"platform 仅支持：{'/'.join(templates.PLATFORM_MAP)}")
            disabled_reason = publish_orchestrator.platform_disabled_reason(platform)
            if disabled_reason:
                raise HTTPException(400, f"平台「{templates.PLATFORM_MAP[platform]['name']}」已停用发布：{disabled_reason}")
        key = (persona, platform)
        if key in seen:
            continue
        seen.add(key)
        combos.append((persona, platform, plabel))
    if not combos:
        raise HTTPException(400, "没有可生成的组合（人群/平台为空）")
    if len(combos) > limit:
        raise HTTPException(400, f"批量生成上限 {limit} 篇，本次组合 {len(combos)} 个：请减少人群/平台或调低 max_articles")

    qids = []
    for x in (body.question_ids or []):
        try:
            qids.append(int(x))
        except Exception:
            continue
    qids = list(dict.fromkeys(qids))
    if qids and body.split_questions and len(combos) > 1:
        assignments = [(qids[i::len(combos)] or [qids[i % len(qids)]]) for i in range(len(combos))]
    else:
        assignments = [list(qids) for _ in combos]

    signals = geo_strategy.platform_signals(db, p.id)
    batch_id = "b" + uuid.uuid4().hex[:10]
    total = len(combos)
    jobs_out = []
    for idx, ((persona, platform, plabel), q) in enumerate(zip(combos, assignments), 1):
        platform_auto = False
        resolved_platform = platform
        if platform:
            plat_label = templates.PLATFORM_MAP[platform]["name"]
        else:
            rec = content_writer.recommend_platforms(persona, custom, signals=signals)
            recs = rec.get("recommendations") or []
            enabled = [r for r in recs if not r.get("disabled")]
            top = (rec.get("top") if rec.get("top") and not rec.get("top").get("disabled")
                   else (enabled[0] if enabled else (rec.get("top") or {})))
            resolved_platform = top.get("key") or "zhihu"
            plat_label = templates.PLATFORM_MAP.get(resolved_platform, {}).get("name", resolved_platform) + "（自动匹配）"
            platform_auto = True
        opts = {"persona": persona, "custom_persona": custom, "platform": platform,
                "question_ids": q, "extra": (body.extra or "").strip()[:500], "batch_id": batch_id}
        job = CollectionJob(
            product_id=p.id, input_type="content_writing",
            input_value=json.dumps(opts, ensure_ascii=False),
            input_summary=f"批量内容生成[{batch_id}] {idx}/{total}：{p.name} × {plabel} → {plat_label}"[:500],
            status="pending",
        )
        db.add(job)
        db.flush()
        jobs_out.append({"job_id": job.id, "persona": persona, "persona_label": plabel,
                         "platform": resolved_platform, "platform_label": plat_label,
                         "platform_auto": platform_auto, "question_ids": q})
    db.commit()
    background_tasks.add_task(_run_batch_jobs, [j["job_id"] for j in jobs_out])
    return {
        "batch_id": batch_id, "total": total, "max_articles": limit,
        "split_questions": bool(qids and body.split_questions and len(combos) > 1),
        "question_ids": qids, "jobs": jobs_out,
        "note": f"已排队 {total} 篇（批次 {batch_id}）：每篇独立走完整 Agent 链路 + 结构化事实核验 → 待人工审核；"
                f"question_ids 为空表示各篇默认回应重点问题",
    }


@app.get("/api/content/articles")
def list_articles(product_id: str = "", platform: str = "", persona: str = "", status: str = "",
                  db: Session = Depends(get_db)):
    query = (db.query(ContentArticle, Product.name)
             .join(Product, ContentArticle.product_id == Product.id)
             .order_by(ContentArticle.id.desc()))
    if product_id.strip().isdigit():
        query = query.filter(ContentArticle.product_id == int(product_id))
    if platform:
        query = query.filter(ContentArticle.platform == platform)
    if persona:
        query = query.filter(ContentArticle.persona == persona)
    if status:
        query = query.filter(ContentArticle.status == status)
    return [article_dict(a, name) for a, name in query.limit(200).all()]


@app.get("/api/content/articles/{aid}")
def get_article(aid: int, db: Session = Depends(get_db)):
    a = _get_article_or_404(db, aid)
    p = db.get(Product, a.product_id)
    return article_dict(a, p.name if p else "")


@app.patch("/api/content/articles/{aid}")
def update_article(aid: int, body: schemas.ContentUpdate, db: Session = Depends(get_db)):
    a = _get_article_or_404(db, aid)
    if body.status is not None:
        raise HTTPException(400, "状态变更请通过人工审核接口：POST /api/content/articles/{id}/review")
    changed_fields = []
    if body.title is not None:
        t = body.title.strip()
        if not t:
            raise HTTPException(400, "标题不能为空")
        t = t[:150]
        if t != (a.title or ""):
            a.title = t
            changed_fields.append("title")
    if body.body is not None:
        b = body.body.strip()
        if not b:
            raise HTTPException(400, "正文不能为空")
        if b != (a.body or ""):
            a.body = b
            a.word_count = content_writer._count_words(b)
            changed_fields.append("body")
    if body.tags is not None:
        tags = []
        for x in body.tags:
            s_ = str(x or "").strip().lstrip("#").strip()
            if s_ and s_ not in tags:
                tags.append(s_[:40])
        tags = tags[:10]
        if tags != _j(a.tags_json, []):
            a.tags_json = json.dumps(tags, ensure_ascii=False)
            changed_fields.append("tags")
    if body.summary is not None:
        s_ = body.summary.strip()[:300]
        if s_ != (a.summary or ""):
            a.summary = s_
            changed_fields.append("summary")

    if changed_fields:
        now_c = utcnow()
        # 1) 版本号 +1，原审核通过版本失效
        a.version = int(a.version or 1) + 1
        a.approved_version = None
        meta = _j(a.meta_json, {})
        new_text = "\n".join([a.title or "", a.summary or "", a.body or ""])
        kept_facts = []
        for f in meta.get("facts_used") or []:
            k, v = str(f.get("key") or ""), str(f.get("value") or "")
            num = "".join(ch for ch in v if ch.isdigit() or ch == ".")[:8]
            if (k and k in new_text) or (v and v in new_text) or (num and num in new_text):
                kept_facts.append({"key": k, "value": v})
        # 2) 自动重新执行结构化事实核验 + 合规审核
        check, comp = _recompute_article_checks(db, a, facts_used=kept_facts)
        meta = _j(a.meta_json, {})
        hist = meta.get("version_history") if isinstance(meta.get("version_history"), list) else []
        hist.append({"version": a.version, "changed_fields": changed_fields,
                     "changed_at": _iso(now_c), "action": "manual_edit",
                     "fact_check_passed": bool(check.get("passed"))})
        meta["version_history"] = hist
        meta["review"] = {"status": "pending_review", "submitted_by": "系统",
                          "submitted_note": f"内容修改（{'/'.join(changed_fields)}）→ v{a.version}，"
                                            f"原审核结果失效并自动重新核验",
                          "submitted_at": _iso(now_c)}
        a.meta_json = json.dumps(meta, ensure_ascii=False)
        a.status = "pending_review"
        db.add(ContentReview(article_id=a.id, action="resubmit", reviewer="系统",
                             note=f"内容修改（{'/'.join(changed_fields)}）→ v{a.version}，"
                                  f"自动重新执行事实核验({'通过' if check.get('passed') else '未通过'})与合规审核，重新进入人工审核",
                             created_at=now_c))
        # 3) queued / draft_saved 发布任务全部失效
        _cancel_article_publications(
            db, a.id, ("queued", "draft_saved"),
            f"文章已修改至 v{a.version} 并重新进入人工审核，原发布任务失效", now_c)
    db.commit()
    db.refresh(a)
    p = db.get(Product, a.product_id)
    return article_dict(a, p.name if p else "")


@app.post("/api/content/articles/{aid}/recheck")
def recheck_article(aid: int, db: Session = Depends(get_db)):
    """只重新执行「结构化事实核验 + 合规审核」并刷新结果（不改文章版本、不改审核状态）；规则更新后用于刷新历史文章的核验记录。"""
    a = _get_article_or_404(db, aid)
    meta = _j(a.meta_json, {})
    _recompute_article_checks(db, a, facts_used=meta.get("facts_used") or [])
    db.commit()
    db.refresh(a)
    p = db.get(Product, a.product_id)
    return article_dict(a, p.name if p else "")


def _duplicate_title_conflicts(db: Session, a: ContentArticle, threshold: float = 0.75):
    """同一商品下标题高度相似的已通过文章：审核通过前拦截同质化标题（v0.7.3）。
    只与已通过文章比对：避免两篇待审稿互相阻塞，同时保证同商品不会有多篇同质稿被通过。"""
    rows = (db.query(ContentArticle)
            .filter(ContentArticle.product_id == a.product_id,
                    ContentArticle.id != a.id,
                    ContentArticle.status == "approved")
            .all())
    out = []
    for other in rows:
        sim = content_writer.title_similarity(a.title, other.title)
        if sim >= threshold:
            out.append((other, sim))
    out.sort(key=lambda x: -x[1])
    return out


def _apply_article_review(db: Session, a: ContentArticle, action: str, reviewer: str, note: str):
    """单篇审核动作（单篇与批量审核共用）：approve 通过 / reject 驳回（必填意见）/ resubmit 驳回后重新提交。
    v0.7：通过前必须重新通过结构化事实核验；通过需绑定当前文章版本；
    v0.7.3：通过前增加标题差异闸门（同一商品下与已通过文章标题 Jaccard≥0.75 阻断）。"""
    now = utcnow()
    if action not in ("approve", "reject", "resubmit"):
        raise HTTPException(400, "action 仅支持 approve / reject / resubmit")

    if action in ("approve", "resubmit"):
        if action == "approve" and a.status != "pending_review":
            raise HTTPException(400, f"仅「待人工审核」的文章可以通过审核（当前状态：{a.status}）")
        if action == "resubmit" and a.status != "rejected":
            raise HTTPException(400, "仅「已驳回」的文章可以重新提交审核（修改内容也会自动重新提交）")
        meta_before = _j(a.meta_json, {})
        check, comp = _recompute_article_checks(db, a, facts_used=meta_before.get("facts_used") or [])
        if action == "approve" and not check.get("passed"):
            errs = check.get("errors") or []
            raise HTTPException(400, "结构化事实核验未通过，禁止审核通过/正式发布：" + "；".join(errs[:3]))
        if action == "approve":
            dups = _duplicate_title_conflicts(db, a)
            if dups:
                other, sim = dups[0]
                raise HTTPException(
                    400,
                    f"标题与文章 #{other.id}《{(other.title or '')[:30]}》相似度 {round(sim * 100)}%，"
                    f"属于同质标题：请先差异化标题（改稿会自动重新核验并重新进入待审），避免平台去重与 AI 引用稀释")
            a.status = "approved"
            a.approved_version = int(a.version or 1)
            detail = note or "人工审核通过"
            db.add(ContentReview(article_id=a.id, action="approve", reviewer=reviewer,
                                 note=f"{detail}（v{a.approved_version}）", created_at=now))
            _set_review_meta(a, "approved", reviewer, detail, now)
        else:
            _enter_review_queue(db, a, reviewer, note or "修改后重新提交人工审核", action="resubmit")
            a.approved_version = None
    elif action == "reject":
        if a.status != "pending_review":
            raise HTTPException(400, f"仅「待人工审核」的文章可以驳回（当前状态：{a.status}）")
        if not note:
            raise HTTPException(400, "驳回必须填写审核意见（原因），便于修改或重新生成")
        a.status = "rejected"
        a.approved_version = None
        db.add(ContentReview(article_id=a.id, action="reject", reviewer=reviewer, note=note, created_at=now))
        _set_review_meta(a, "rejected", reviewer, note, now)


@app.post("/api/content/articles/{aid}/review")
def review_article(aid: int, body: schemas.ContentReviewRequest, db: Session = Depends(get_db)):
    """人工审核动作：approve 通过 / reject 驳回（必填意见）/ resubmit 驳回后重新提交。
    v0.7：通过前必须重新通过结构化事实核验；通过需绑定当前文章版本。"""
    a = _get_article_or_404(db, aid)
    action = (body.action or "").strip()
    reviewer = (body.reviewer or "").strip()[:60] or "人工审核员"
    note = (body.note or "").strip()[:1000]
    _apply_article_review(db, a, action, reviewer, note)
    db.commit()
    db.refresh(a)
    p = db.get(Product, a.product_id)
    return article_dict(a, p.name if p else "")


@app.post("/api/content/articles/review-batch")
def review_articles_batch(body: schemas.ContentReviewBatchRequest, db: Session = Depends(get_db)):
    """批量人工审核（v0.7.3）：逐篇执行 approve/reject/resubmit，按篇提交事务；逐条返回成功/失败原因。"""
    ids = []
    for x in body.article_ids or []:
        try:
            aid = int(x)
        except Exception:
            continue
        if aid not in ids:
            ids.append(aid)
    if not ids:
        raise HTTPException(400, "article_ids 不能为空")
    if len(ids) > 50:
        raise HTTPException(400, "单次批量审核上限 50 篇")
    action = (body.action or "").strip()
    if action not in ("approve", "reject", "resubmit"):
        raise HTTPException(400, "action 仅支持 approve / reject / resubmit")
    reviewer = (body.reviewer or "").strip()[:60] or "人工审核员"
    note = (body.note or "").strip()[:1000]
    if action == "reject" and not note:
        raise HTTPException(400, "驳回必须填写审核意见（原因），便于修改或重新生成")
    results = []
    for aid in ids:
        a = db.get(ContentArticle, aid)
        if not a:
            results.append({"article_id": aid, "ok": False, "error": "文章不存在"})
            continue
        try:
            _apply_article_review(db, a, action, reviewer, note)
            db.commit()
            db.refresh(a)
            results.append({"article_id": aid, "ok": True, "status": a.status,
                            "version": int(a.version or 1)})
        except HTTPException as e:
            db.rollback()
            results.append({"article_id": aid, "ok": False, "error": str(e.detail)})
        except Exception as e:  # 单篇异常不拖垮整批
            db.rollback()
            results.append({"article_id": aid, "ok": False, "error": f"审核失败：{e}"})
    ok = sum(1 for r in results if r["ok"])
    return {"action": action, "total": len(ids), "succeeded": ok,
            "failed": len(ids) - ok, "results": results}


@app.get("/api/content/articles/{aid}/reviews")
def list_article_reviews(aid: int, db: Session = Depends(get_db)):
    _get_article_or_404(db, aid)
    rows = (db.query(ContentReview).filter(ContentReview.article_id == aid)
            .order_by(ContentReview.id.desc()).all())
    return [review_dict(r) for r in rows]


@app.get("/api/content/review-summary")
def content_review_summary(db: Session = Depends(get_db)):
    rows = db.execute(select(ContentArticle.status, func.count(ContentArticle.id)).group_by(ContentArticle.status)).all()
    counts = {r[0]: r[1] for r in rows}
    pending = db.query(ContentArticle).filter(ContentArticle.status == "pending_review").all()
    with_warn = sum(1 for a in pending if _j(a.meta_json, {}).get("warnings"))
    return {
        "total": sum(counts.values()),
        "pending_review": counts.get("pending_review", 0),
        "approved": counts.get("approved", 0),
        "rejected": counts.get("rejected", 0),
        "pending_with_warnings": with_warn,
    }


@app.get("/api/content/review-queue")
def content_review_queue(db: Session = Depends(get_db)):
    rows = (db.query(ContentArticle, Product.name)
            .join(Product, ContentArticle.product_id == Product.id)
            .filter(ContentArticle.status == "pending_review")
            .order_by(ContentArticle.id.asc()).all())
    return [article_dict(a, name) for a, name in rows]


@app.get("/api/content/skills")
def content_skills():
    """主Agent / 子Agent / 技能库目录（含生成与发布两条流水线，用于说明编排与选技能规则）。"""
    return skills.public_catalog()


# ---------------------------------------------------------------- 发布中心（模块六：发布主Agent → 浏览器发布子Agent）

def publication_dict(p: ContentPublication) -> dict:
    art = p.article
    meta = _j(p.meta_json, {})
    return {
        "id": p.id, "article_id": p.article_id,
        "article_title": art.title if art else "", "article_platform": art.platform if art else "",
        "platform": p.platform, "platform_label": p.platform_label or "",
        "account": p.account or "", "status": p.status or "queued",
        "status_label": publish_orchestrator.KIND_LABELS.get(p.status, p.status),
        "skill_id": p.skill_id or "", "skill_name": p.skill_name or "",
        "preflight": _j(p.preflight_json, {}),
        "plan": _j(p.plan_json, []),
        "meta": meta,
        "package": meta.get("package") or {},
        "url": p.url or "", "post_id": p.post_id or "",
        "result_note": p.result_note or "", "evidence": _j(p.evidence_json, []),
        "worker": p.worker or "",
        "article_version": int(p.article_version or 1), "article_hash": p.article_hash or "",
        "product_snapshot_hash": p.product_snapshot_hash or "",
        "product_snapshot": _j(p.product_snapshot_json, {}),
        "idempotency_key": p.idempotency_key or "",
        "claimed_at": _iso(p.claimed_at), "finished_at": _iso(p.finished_at),
        "created_at": _iso(p.created_at), "updated_at": _iso(p.updated_at),
    }


def _get_publication_or_404(db: Session, pub_id: int) -> ContentPublication:
    p = db.get(ContentPublication, pub_id)
    if not p:
        raise HTTPException(404, "发布任务不存在")
    return p


def _create_publication_for_article(db: Session, a: ContentArticle, platform: str = "",
                                    account: str = "", idempotency_key: str = "") -> ContentPublication:
    """为单篇文章创建发布任务（单篇 / 批量共用）：校验审核状态与事实核验、绑定版本与商品快照、幂等防重。"""
    if a.status != "approved":
        cur = {"pending_review": "待人工审核", "rejected": "已驳回"}.get(a.status, a.status)
        raise HTTPException(400, f"仅人工审核通过（approved）的文章可以发布，当前状态：{cur}；请先到「内容生产」完成人工审核")
    cur_ver = int(a.version or 1)
    if a.approved_version is not None and int(a.approved_version) != cur_ver:
        raise HTTPException(400, f"审核通过版本 v{a.approved_version} 与当前文章版本 v{cur_ver} 不一致，请重新提交人工审核")
    # 发布前按当前已核验知识库重新核验（旧文章也能得到最新核验结果）
    meta_a = _j(a.meta_json, {})
    check, comp = _recompute_article_checks(db, a, facts_used=meta_a.get("facts_used") or [])
    if not check.get("passed"):
        errs = check.get("errors") or []
        raise HTTPException(400, "文章未通过结构化事实核验，禁止创建发布任务：" + "；".join(errs[:3]))
    if a.approved_version is None:
        a.approved_version = cur_ver
    product = db.get(Product, a.product_id)
    platform = (platform or a.platform or "").strip()
    if platform not in templates.PLATFORM_MAP:
        raise HTTPException(400, f"platform 仅支持：{'/'.join(templates.PLATFORM_MAP)}")
    disabled_reason = publish_orchestrator.platform_disabled_reason(platform)
    if disabled_reason:
        raise HTTPException(400, f"平台「{templates.PLATFORM_MAP[platform]['name']}」已停用发布：{disabled_reason}")
    if platform not in publish_orchestrator.PUBLISH_PLAYBOOKS:
        raise HTTPException(400, f"平台「{templates.PLATFORM_MAP[platform]['name']}」暂未配置浏览器发布剧本")

    article_hash = snapshots.article_content_hash(a)
    psnap = snapshots.product_snapshot(product)
    p_hash = psnap["snapshot_hash"]
    idem = (idempotency_key or "").strip()[:160] or \
        f"art{a.id}-v{cur_ver}-{platform}-{article_hash[:12]}-{p_hash[:12]}"
    existing_idem = db.query(ContentPublication).filter(ContentPublication.idempotency_key == idem).first()
    if existing_idem:
        return existing_idem   # 幂等：同键重复请求返回同一任务，不重复创建/发布

    existing = (db.query(ContentPublication)
                .filter(ContentPublication.article_id == a.id, ContentPublication.platform == platform,
                        ContentPublication.status.in_(["queued", "processing", "published"]))
                .order_by(ContentPublication.id.desc()).first())
    if existing:
        st = publish_orchestrator.KIND_LABELS.get(existing.status, existing.status)
        raise HTTPException(400, f"该文章在「{existing.platform_label}」已有发布任务 #{existing.id}（{st}），请勿重复创建")
    account = (account or "").strip()[:120]
    try:
        data = publish_orchestrator.prepare_publication(a, platform, account)
    except ValueError as e:
        raise HTTPException(400, str(e))
    data["meta"]["binding"] = {
        "article_version": cur_ver, "article_hash": article_hash,
        "product_snapshot_hash": p_hash, "product_snapshot_facts": psnap.get("fact_count", 0),
    }
    pub = ContentPublication(
        article_id=a.id, platform=platform, platform_label=templates.PLATFORM_MAP[platform]["name"],
        account=account, status="queued",
        skill_id=data["skill_id"], skill_name=data["skill_name"],
        preflight_json=json.dumps(data["preflight"], ensure_ascii=False),
        plan_json=json.dumps(data["plan"], ensure_ascii=False),
        meta_json=json.dumps(data["meta"], ensure_ascii=False),
        article_version=cur_ver, article_hash=article_hash,
        product_snapshot_json=json.dumps(psnap, ensure_ascii=False),
        product_snapshot_hash=p_hash, idempotency_key=idem,
    )
    db.add(pub)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing_idem = db.query(ContentPublication).filter(ContentPublication.idempotency_key == idem).first()
        if existing_idem:
            return existing_idem
        raise HTTPException(409, "发布任务并发创建冲突，请刷新后重试")
    db.refresh(pub)
    return pub


@app.post("/api/content/articles/{aid}/publish", status_code=201)
def create_publication(aid: int, body: schemas.PublishCreate, db: Session = Depends(get_db)):
    """发布主 Agent 生成发布任务：仅已审核通过且事实核验通过的文章可发布；绑定文章版本 + 商品数据快照；幂等防重。"""
    a = _get_article_or_404(db, aid)
    pub = _create_publication_for_article(db, a, body.platform, body.account, body.idempotency_key)
    return publication_dict(pub)


@app.post("/api/publish/tasks/batch", status_code=201)
def create_publications_batch(body: schemas.PublishBatchCreate, db: Session = Depends(get_db)):
    """批量生成发布任务（v0.7.3）：逐篇校验事实核验 / 版本 / 快照，按篇提交；逐条返回成功/失败原因。
    platform 留空时按每篇文章原平台；指定 platform 时全部文章投该平台。"""
    ids = []
    for x in body.article_ids or []:
        try:
            aid = int(x)
        except Exception:
            continue
        if aid not in ids:
            ids.append(aid)
    if not ids:
        raise HTTPException(400, "article_ids 不能为空")
    if len(ids) > 50:
        raise HTTPException(400, "单次批量发布上限 50 篇")
    platform = (body.platform or "").strip()
    if platform:
        if platform not in templates.PLATFORM_MAP:
            raise HTTPException(400, f"platform 仅支持：{'/'.join(templates.PLATFORM_MAP)}")
        disabled_reason = publish_orchestrator.platform_disabled_reason(platform)
        if disabled_reason:
            raise HTTPException(400, f"平台「{templates.PLATFORM_MAP[platform]['name']}」已停用发布：{disabled_reason}")
        if platform not in publish_orchestrator.PUBLISH_PLAYBOOKS:
            raise HTTPException(400, f"平台「{templates.PLATFORM_MAP[platform]['name']}」暂未配置浏览器发布剧本")
    account = (body.account or "").strip()[:120]
    results = []
    for aid in ids:
        a = db.get(ContentArticle, aid)
        if not a:
            results.append({"article_id": aid, "ok": False, "error": "文章不存在"})
            continue
        try:
            pub = _create_publication_for_article(db, a, platform, account, "")
            db.refresh(pub)
            results.append({"article_id": aid, "ok": True, "task": publication_dict(pub)})
        except HTTPException as e:
            db.rollback()
            results.append({"article_id": aid, "ok": False, "error": str(e.detail)})
        except Exception as e:  # 单篇异常不拖垮整批
            db.rollback()
            results.append({"article_id": aid, "ok": False, "error": f"生成发布任务失败：{e}"})
    created = sum(1 for r in results if r["ok"])
    return {"total": len(ids), "created": created, "failed": len(ids) - created, "tasks": results}


@app.get("/api/content/articles/{aid}/cover")
def get_article_cover(aid: int, platform: str = "", w: int = 0, h: int = 0, db: Session = Depends(get_db)):
    """封面制作子Agent 产物：按平台封面规格渲染「参数快照」PNG（数据只取知识库），浏览器发布子Agent 下载上传。"""
    a = _get_article_or_404(db, aid)
    pkey = (platform or a.platform or "smzdm").strip()
    if pkey not in templates.PLATFORM_MAP:
        raise HTTPException(400, f"platform 仅支持：{'/'.join(templates.PLATFORM_MAP)}")
    spec = cover_maker.spec_for(pkey)
    width = max(300, min(2400, int(w) if w else int(spec["size"][0])))
    height = max(200, min(2400, int(h) if h else int(spec["size"][1])))
    try:
        png = cover_maker.render_cover(a.product, a.title, pkey, width, height)
    except Exception as e:  # 字体 / Pillow 缺失等
        raise HTTPException(500, f"封面图生成失败：{e}")
    return Response(
        content=png,
        media_type="image/png",
        headers={
            "Content-Disposition": f'inline; filename="geo_cover_{pkey}_{width}x{height}.png"',
            "Cache-Control": "public, max-age=300",
        },
    )


@app.get("/api/publish/tasks")
def list_publication_tasks(status: str = "", platform: str = "", article_id: str = "",
                           db: Session = Depends(get_db)):
    query = db.query(ContentPublication).order_by(ContentPublication.id.desc())
    if status:
        query = query.filter(ContentPublication.status == status)
    if platform:
        query = query.filter(ContentPublication.platform == platform)
    if article_id.strip().isdigit():
        query = query.filter(ContentPublication.article_id == int(article_id))
    return [publication_dict(p) for p in query.limit(300).all()]


@app.get("/api/publish/tasks/{pub_id}")
def get_publication_task(pub_id: int, db: Session = Depends(get_db)):
    return publication_dict(_get_publication_or_404(db, pub_id))


def _expire_publication(db: Session, p: ContentPublication, reason: str):
    now = utcnow()
    p.status = "canceled"
    p.result_note = reason[:1000]
    p.finished_at = now
    meta = _j(p.meta_json, {})
    be = meta.get("browser_execution") if isinstance(meta.get("browser_execution"), dict) else {}
    be.update({"status": "canceled", "finished_at": _iso(now), "note": p.result_note})
    meta["browser_execution"] = be
    p.meta_json = json.dumps(meta, ensure_ascii=False)
    db.commit()


_PUBLISH_QUEUE_LOCK = threading.Lock()


def _publish_cooldown_seconds() -> int:
    try:
        return max(0, int(os.getenv("PUBLISH_PLATFORM_COOLDOWN_SECONDS", "0") or 0))
    except Exception:
        return 0


def _claim_publication(db: Session, p: ContentPublication, worker: str) -> ContentPublication:
    """原子领取单个任务（单任务领取与队列领取共用）：先校验版本/快照绑定，再条件 UPDATE 防并发。"""
    if p.status not in ("queued", "draft_saved"):
        st = publish_orchestrator.KIND_LABELS.get(p.status, p.status)
        raise HTTPException(400, f"仅待发布（queued）或已存草稿（draft_saved）任务可领取，当前任务 #{p.id} 状态：{st}")
    article = db.get(ContentArticle, p.article_id)
    product = db.get(Product, article.product_id) if article else None
    issues = publish_orchestrator.publication_binding_issues(p, article, product)
    if issues:
        _expire_publication(db, p, "发布任务版本/快照失效：" + "；".join(issues))
        raise HTTPException(409, "发布任务已失效：" + "；".join(issues))
    now = utcnow()
    res = db.execute(
        update(ContentPublication)
        .where(ContentPublication.id == p.id, ContentPublication.status.in_(["queued", "draft_saved"]))
        .values(status="processing", worker=worker, claimed_at=now)
    )
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "任务已被其他执行者领取或状态已变更，请刷新后查看")
    p = db.get(ContentPublication, p.id)
    meta = _j(p.meta_json, {})
    be = meta.get("browser_execution") if isinstance(meta.get("browser_execution"), dict) else {}
    be.update({"status": "processing", "worker": worker, "started_at": _iso(now)})
    meta["browser_execution"] = be
    p.meta_json = json.dumps(meta, ensure_ascii=False)
    db.commit()
    db.refresh(p)
    return p


@app.post("/api/publish/tasks/{pub_id}/claim")
def claim_publication_task(pub_id: int, body: schemas.PublishClaim, db: Session = Depends(get_db)):
    """浏览器发布子Agent 领取任务：原子条件更新防并发重复领取；领取前校验文章版本/快照绑定。"""
    p = _get_publication_or_404(db, pub_id)
    worker = (body.worker or "").strip()[:120] or "browser-publisher-subagent"
    p = _claim_publication(db, p, worker)
    return publication_dict(p)


@app.get("/api/publish/queue")
def get_publish_queue(limit: int = 30, db: Session = Depends(get_db)):
    """发布队列（v0.7.3）：按创建时间 FIFO 展示待发布任务 + 正在发布任务；用于批量发布与浏览器子Agent 串行执行。"""
    try:
        lim = max(1, min(200, int(limit or 30)))
    except Exception:
        lim = 30
    q = (db.query(ContentPublication)
         .filter(ContentPublication.status == "queued")
         .order_by(ContentPublication.created_at.asc(), ContentPublication.id.asc()))
    processing = (db.query(ContentPublication)
                  .filter(ContentPublication.status == "processing")
                  .order_by(ContentPublication.claimed_at.asc(), ContentPublication.id.asc()).all())
    return {
        "total_queued": q.count(),
        "queued": [publication_dict(x) for x in q.limit(lim).all()],
        "processing": [publication_dict(x) for x in processing],
        "cooldown_seconds": _publish_cooldown_seconds(),
        "rule": "按创建时间 FIFO；同一平台同时只允许 1 个发布中任务；可用 PUBLISH_PLATFORM_COOLDOWN_SECONDS 设置同平台两次发布的最小间隔",
    }


@app.post("/api/publish/queue/next")
def claim_next_publication(body: schemas.PublishQueueNext, db: Session = Depends(get_db)):
    """领取发布队列中的下一个可执行任务（v0.7.3）：FIFO + 同平台串行 + 可选冷却 + 原子防重领取。
    draft_saved 草稿不进入队列，需按任务 id 单独 claim 续发。"""
    worker = (body.worker or "").strip()[:120] or "browser-publisher-subagent"
    platform_filter = (body.platform or "").strip()
    if platform_filter and platform_filter not in templates.PLATFORM_MAP:
        raise HTTPException(400, f"platform 仅支持：{'/'.join(templates.PLATFORM_MAP)}")
    with _PUBLISH_QUEUE_LOCK:
        now = utcnow()
        cooldown = _publish_cooldown_seconds()
        busy = {p.platform for p in (db.query(ContentPublication)
                                     .filter(ContentPublication.status == "processing").all())}
        last_published = {}
        if cooldown > 0:
            for pp in (db.query(ContentPublication)
                       .filter(ContentPublication.status == "published")
                       .order_by(ContentPublication.finished_at.desc()).all()):
                if pp.platform not in last_published:
                    last_published[pp.platform] = pp.finished_at or pp.updated_at or pp.created_at
        candidates = (db.query(ContentPublication)
                      .filter(ContentPublication.status == "queued")
                      .order_by(ContentPublication.created_at.asc(), ContentPublication.id.asc())
                      .limit(200).all())
        for cand in candidates:
            if platform_filter and cand.platform != platform_filter:
                continue
            if cand.platform in busy:
                continue
            if cooldown > 0 and cand.platform in last_published:
                last_dt = last_published[cand.platform]
                if last_dt and (now - last_dt).total_seconds() < cooldown:
                    continue
            try:
                claimed = _claim_publication(db, cand, worker)
                busy.add(cand.platform)
                remaining = (db.query(ContentPublication)
                             .filter(ContentPublication.status == "queued").count())
                return {"task": publication_dict(claimed), "queue_remaining": remaining,
                        "message": "已领取下一个发布任务"}
            except HTTPException as e:
                if e.status_code == 409:
                    db.rollback()
                    continue
                raise
        remaining = (db.query(ContentPublication)
                     .filter(ContentPublication.status == "queued").count())
        return {"task": None, "queue_remaining": remaining,
                "message": "队列中没有可领取的任务（可能为空、同平台有其他任务在发布中，或处于冷却期）"}


@app.post("/api/publish/tasks/{pub_id}/result")
def report_publication_result(pub_id: int, body: schemas.PublishResult, db: Session = Depends(get_db)):
    """浏览器发布子Agent 回填结果（v0.7）：幂等 + 并发控制 + 最终发布前版本/快照复核。"""
    p = _get_publication_or_404(db, pub_id)
    status = (body.status or "").strip()
    if status not in ("published", "draft_saved", "failed"):
        raise HTTPException(400, "status 仅支持 published / draft_saved / failed")
    url, post_id = (body.url or "").strip()[:1024], (body.post_id or "").strip()[:128]
    note = (body.note or "").strip()[:1000]
    worker = (body.worker or "").strip()
    # 幂等：已发布任务的重复回填
    if p.status == "published":
        if status == "published" and url == (p.url or "") and post_id == (p.post_id or "") and (not worker or worker == (p.worker or "")):
            return publication_dict(p)   # 幂等返回，不重复写入/发布
        raise HTTPException(409, f"任务 #{p.id} 已发布，不能重复回填不同结果")
    if p.status not in ("queued", "processing", "draft_saved"):
        st = publish_orchestrator.KIND_LABELS.get(p.status, p.status)
        raise HTTPException(400, f"仅待发布/发布中/已存草稿的任务可回填结果，当前任务 #{p.id} 状态：{st}")
    if status in ("published", "draft_saved") and not (url or note):
        raise HTTPException(400, "已发布 / 已存草稿请至少提供作品链接 url 或说明 note")
    if status == "failed" and not note:
        raise HTTPException(400, "发布失败请填写 note 说明失败原因")

    # 最终发布前复核版本绑定（processing 状态也必须重新检查）
    article = db.get(ContentArticle, p.article_id)
    product = db.get(Product, article.product_id) if article else None
    if status in ("published", "draft_saved") or p.status == "processing":
        issues = publish_orchestrator.publication_binding_issues(p, article, product)
        if issues:
            if status != "failed":
                _expire_publication(db, p, "发布前复核失败，任务作废：" + "；".join(issues))
                raise HTTPException(409, "文章版本/商品快照已变更，发布任务已作废：" + "；".join(issues))
    old_status = p.status
    try:
        publish_orchestrator.record_result(p, status, url, post_id, note, worker, body.evidence or [])
    except ValueError as e:
        raise HTTPException(400, str(e))
    # 并发控制：仅允许从 old_status 原子流转一次
    res = db.execute(
        update(ContentPublication)
        .where(ContentPublication.id == pub_id, ContentPublication.status == old_status)
        .values(status=p.status, url=p.url, post_id=p.post_id, result_note=p.result_note,
                worker=p.worker, evidence_json=p.evidence_json, finished_at=p.finished_at,
                meta_json=p.meta_json)
    )
    if res.rowcount != 1:
        db.rollback()
        cur = db.get(ContentPublication, pub_id)
        if cur and cur.status == "published" and status == "published" and url == (cur.url or "") and post_id == (cur.post_id or ""):
            return publication_dict(cur)
        raise HTTPException(409, "任务状态已被并发修改，请刷新后查看")
    db.commit()
    db.refresh(p)
    return publication_dict(p)


@app.post("/api/publish/tasks/{pub_id}/cancel")
def cancel_publication_task(pub_id: int, db: Session = Depends(get_db)):
    p = _get_publication_or_404(db, pub_id)
    if p.status != "queued":
        st = publish_orchestrator.KIND_LABELS.get(p.status, p.status)
        raise HTTPException(400, f"仅待发布（queued）任务可取消，当前状态：{st}")
    now = utcnow()
    p.status = "canceled"
    p.result_note = "人工取消发布任务"
    p.finished_at = now
    meta = _j(p.meta_json, {})
    be = meta.get("browser_execution") if isinstance(meta.get("browser_execution"), dict) else {}
    be.update({"status": "canceled", "finished_at": _iso(now), "note": p.result_note})
    meta["browser_execution"] = be
    p.meta_json = json.dumps(meta, ensure_ascii=False)
    db.commit()
    db.refresh(p)
    return publication_dict(p)


@app.get("/api/publish/summary")
def publish_summary(db: Session = Depends(get_db)):
    rows = db.execute(select(ContentPublication.status, func.count(ContentPublication.id))
                      .group_by(ContentPublication.status)).all()
    counts = {r[0]: r[1] for r in rows}
    return {
        "total": sum(counts.values()),
        "queued": counts.get("queued", 0),
        "processing": counts.get("processing", 0),
        "published": counts.get("published", 0),
        "draft_saved": counts.get("draft_saved", 0),
        "failed": counts.get("failed", 0),
        "canceled": counts.get("canceled", 0),
        "disabled_platforms": publish_orchestrator.DISABLED_PLATFORMS,
    }


@app.post("/api/content/articles/{aid}/regenerate", status_code=201)
def regenerate_article(aid: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    a = _get_article_or_404(db, aid)
    p = _get_product_or_404(db, a.product_id)
    meta = _j(a.meta_json, {})
    saved = meta.get("options") if isinstance(meta.get("options"), dict) else {}
    opts = {
        "persona": saved.get("persona") or a.persona,
        "custom_persona": saved.get("custom_persona") or "",
        "platform": saved.get("platform") or ("" if meta.get("platform_auto") else a.platform),
        "question_ids": saved.get("question_ids") or [q.get("id") for q in (meta.get("target_questions") or []) if q.get("id")],
        "extra": saved.get("extra") or "",
    }
    job = CollectionJob(
        product_id=p.id, input_type="content_writing",
        input_value=json.dumps(opts, ensure_ascii=False),
        input_summary=f"重新生成：文章 #{a.id}《{a.title[:40]}》→ {a.platform_label}"[:500],
        status="pending",
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    background_tasks.add_task(orchestrator.run_content_job, job.id)
    return {"job_id": job.id, "status": job.status, "human_review_required": True}


@app.delete("/api/content/articles/{aid}", status_code=204)
def delete_article(aid: int, db: Session = Depends(get_db)):
    a = _get_article_or_404(db, aid)
    db.delete(a)
    db.commit()


# ---------------------------------------------------------------- 审核

@app.post("/api/products/{pid}/audit")
def audit_product(pid: int, body: schemas.AuditRequest, db: Session = Depends(get_db)):
    p = _get_product_or_404(db, pid)
    if body.action not in AUDIT_ACTIONS:
        raise HTTPException(400, "action 仅支持 submit / approve / reject / reset")
    new_status, default_detail = AUDIT_ACTIONS[body.action]
    p.status = new_status
    db.add(AuditLog(product_id=p.id, action=body.action, detail=(body.detail or "").strip() or default_detail))
    db.commit()
    db.refresh(p)
    return product_detail(p)


# ---------------------------------------------------------------- 采集任务

@app.post("/api/collect", status_code=201)
def collect(req: schemas.CollectRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    if req.input_type not in ("url", "text"):
        raise HTTPException(400, "input_type 仅支持 url / text（文件请走上传接口）")
    value = (req.value or "").strip()
    if not value:
        raise HTTPException(400, "输入内容不能为空")
    if req.input_type == "url" and not value.startswith(("http://", "https://")):
        raise HTTPException(400, "链接需以 http:// 或 https:// 开头")
    summary = value[:500] if req.input_type == "url" else (value[:120].replace("\n", " ") + ("…" if len(value) > 120 else ""))
    job = CollectionJob(
        input_type=req.input_type, input_value=value, input_summary=summary,
        product_id=req.product_id, status="pending",
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    background_tasks.add_task(pipeline.run_job, job.id)
    return {"id": job.id, "status": job.status}


@app.post("/api/collect/upload", status_code=201)
async def collect_upload(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    product_id: str = Form(""),
    db: Session = Depends(get_db),
):
    ext = Path(file.filename or "").suffix.lower()
    mapping = {
        ".pdf": "pdf", ".xlsx": "excel", ".csv": "excel",
        ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image",
    }
    if ext not in mapping:
        raise HTTPException(400, f"暂不支持 {ext or '未知'} 格式（支持 .pdf / .xlsx / .csv / .png / .jpg / .jpeg / .webp）")
    content = await file.read()
    if not content:
        raise HTTPException(400, "文件为空")
    if len(content) > MAX_UPLOAD:
        raise HTTPException(400, "文件超过 25MB 限制")
    os.makedirs(pipeline.UPLOADS_DIR, exist_ok=True)
    saved = os.path.join(pipeline.UPLOADS_DIR, f"{uuid.uuid4().hex}{ext}")
    with open(saved, "wb") as f:
        f.write(content)
    pid = int(product_id) if str(product_id).strip().isdigit() else None
    job = CollectionJob(
        input_type=mapping[ext], input_value=saved,
        input_summary=(file.filename or "上传文件")[:200], product_id=pid, status="pending",
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    background_tasks.add_task(pipeline.run_job, job.id)
    return {"id": job.id, "status": job.status}


@app.get("/api/jobs")
def list_jobs(db: Session = Depends(get_db)):
    jobs = db.query(CollectionJob).order_by(CollectionJob.id.desc()).limit(100).all()
    return [job_dict(j) for j in jobs]


@app.get("/api/jobs/{jid}")
def get_job(jid: int, db: Session = Depends(get_db)):
    j = db.get(CollectionJob, jid)
    if not j:
        raise HTTPException(404, "任务不存在")
    return job_dict(j)


# ---------------------------------------------------------------- 内容策略 / 资料补充任务（v0.7 模块六/七）

@app.get("/api/products/{pid}/content-strategy")
def product_content_strategy(pid: int, persona: str = "general", custom_persona: str = "",
                             db: Session = Depends(get_db)):
    """内容策略数据：AI 竞品 / 竞品被推荐原因 / AI 引用网站文章 / 我方公开信息缺口 / 历史效果 / 选题与渠道策略。"""
    p = _get_product_or_404(db, pid)
    return geo_strategy.build_content_strategy(db, p.id, persona=persona, custom_persona=custom_persona)


@app.get("/api/products/{pid}/gap-tasks")
def list_gap_tasks(pid: int, status: str = "", db: Session = Depends(get_db)):
    p = _get_product_or_404(db, pid)
    q = db.query(DataGapTask).filter(DataGapTask.product_id == p.id)
    if status:
        q = q.filter(DataGapTask.status == status)
    rows = q.order_by(DataGapTask.priority.desc(), DataGapTask.id.desc()).all()
    return {"product_id": p.id, "total": len(rows), "tasks": [geo_strategy.gap_task_dict(t) for t in rows]}


@app.patch("/api/gap-tasks/{tid}")
def update_gap_task(tid: int, body: schemas.GapTaskUpdate, db: Session = Depends(get_db)):
    t = db.get(DataGapTask, tid)
    if not t:
        raise HTTPException(404, "资料补充任务不存在")
    if body.status is not None:
        if body.status not in ("open", "in_progress", "resolved", "ignored"):
            raise HTTPException(400, "status 仅支持 open / in_progress / resolved / ignored")
        t.status = body.status
    if body.priority is not None:
        t.priority = max(0, min(100, int(body.priority)))
    if body.detail is not None:
        t.detail = body.detail.strip()[:1000]
    if body.source_hint is not None:
        t.source_hint = body.source_hint.strip()[:500]
    t.updated_at = utcnow()
    db.commit()
    db.refresh(t)
    return geo_strategy.gap_task_dict(t)


# ---------------------------------------------------------------- 模块七：GEO 效果监测

def _ai_traffic_dict(r: AiTrafficRecord) -> dict:
    return {"id": r.id, "product_id": r.product_id, "engine": r.engine or "",
            "referrer": r.referrer or "", "traffic_date": r.traffic_date or "",
            "visits": int(r.visits or 0), "leads": int(r.leads or 0),
            "orders": int(r.orders or 0), "revenue": round(float(r.revenue or 0), 2),
            "note": r.note or "", "created_at": _iso(r.created_at)}


@app.post("/api/ai-traffic", status_code=201)
def create_ai_traffic(body: schemas.AiTrafficCreate, db: Session = Depends(get_db)):
    """AI 流量/转化归因录入（v0.8）：来自 AI 引擎的访问/线索/订单记录，按日聚合。"""
    _get_product_or_404(db, body.product_id)
    engine = (body.engine or "").strip()[:32] or "豆包"
    td = (body.traffic_date or "").strip()[:10] or utcnow().strftime("%Y-%m-%d")
    import re as _re
    if not _re.fullmatch(r"\d{4}-\d{2}-\d{2}", td):
        raise HTTPException(400, "traffic_date 格式应为 YYYY-MM-DD")
    if min(int(body.visits or 0), int(body.leads or 0), int(body.orders or 0)) < 0 or float(body.revenue or 0) < 0:
        raise HTTPException(400, "visits/leads/orders/revenue 不能为负")
    r = AiTrafficRecord(
        product_id=body.product_id, engine=engine, referrer=(body.referrer or "").strip()[:256],
        traffic_date=td, visits=int(body.visits or 0), leads=int(body.leads or 0),
        orders=int(body.orders or 0), revenue=float(body.revenue or 0), note=(body.note or "").strip(),
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    return _ai_traffic_dict(r)


@app.get("/api/ai-traffic")
def list_ai_traffic(product_id: str = "", engine: str = "", date_from: str = "", date_to: str = "",
                    db: Session = Depends(get_db)):
    q = db.query(AiTrafficRecord)
    if product_id.strip().isdigit():
        q = q.filter(AiTrafficRecord.product_id == int(product_id))
    if engine.strip():
        q = q.filter(AiTrafficRecord.engine == engine.strip())
    if date_from.strip():
        q = q.filter(AiTrafficRecord.traffic_date >= date_from.strip()[:10])
    if date_to.strip():
        q = q.filter(AiTrafficRecord.traffic_date <= date_to.strip()[:10])
    rows = q.order_by(AiTrafficRecord.traffic_date.desc(), AiTrafficRecord.id.desc()).limit(500).all()
    return [_ai_traffic_dict(r) for r in rows]


@app.delete("/api/ai-traffic/{rid}", status_code=204)
def delete_ai_traffic(rid: int, db: Session = Depends(get_db)):
    r = db.get(AiTrafficRecord, rid)
    if not r:
        raise HTTPException(404, "AI 流量记录不存在")
    db.delete(r)
    db.commit()


@app.post("/api/geo/site-audit")
def geo_site_audit(body: schemas.SiteAuditRequest):
    """站点 / 官方商品页 GEO 就绪度审计（只读 GET）：robots 放行 AI 爬虫、llms.txt、sitemap、JSON-LD、可提取正文。"""
    try:
        return site_audit.audit_url(body.url)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/effect/overview")
def effect_overview(product_id: str = "", engine: str = "", question_id: str = "",
                    channel: str = "", date_from: str = "", date_to: str = "",
                    publication_id: str = "", db: Session = Depends(get_db)):
    """发布前后效果对比：按商品/AI 平台/问题/发布时间/渠道筛选；同问题集对比；指标公式与有效样本量。"""
    return effect_monitor.overview(
        db, product_id=product_id, engine=engine, question_id=question_id, channel=channel,
        date_from=date_from, date_to=date_to, publication_id=publication_id,
    )


@app.post("/api/effect/monitor", status_code=201)
def create_monitor_record(body: schemas.EffectMonitorCreate, db: Session = Depends(get_db)):
    p = _get_product_or_404(db, body.product_id)
    ch = geo_strategy.map_channel_to_platform(body.channel or "") or (body.channel or "").strip()
    if not ch:
        raise HTTPException(400, "channel 不能为空（如 zhihu / smzdm / toutiao / 知乎…）")
    st = (body.index_status or "unknown").strip().lower()
    if st not in ("indexed", "not_indexed", "pending", "unknown"):
        raise HTTPException(400, "index_status 仅支持 indexed / not_indexed / pending / unknown")
    if body.publication_id:
        pub = db.get(ContentPublication, body.publication_id)
        if not pub:
            raise HTTPException(400, "publication_id 不存在")
    rec = IndexMonitorRecord(
        product_id=p.id, publication_id=body.publication_id, article_id=body.article_id,
        channel=ch[:64], url=(body.url or "").strip()[:1024], index_status=st,
        engine=(body.engine or "").strip()[:64], note=(body.note or "").strip(),
        checked_by=(body.checked_by or "").strip()[:64], checked_at=utcnow(),
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return effect_monitor.monitor_dict(rec)


@app.get("/api/effect/monitor")
def list_monitor_records(product_id: str = "", channel: str = "", publication_id: str = "",
                         db: Session = Depends(get_db)):
    q = db.query(IndexMonitorRecord).order_by(IndexMonitorRecord.checked_at.desc(), IndexMonitorRecord.id.desc())
    if product_id.strip().isdigit():
        q = q.filter(IndexMonitorRecord.product_id == int(product_id))
    if channel:
        ch = geo_strategy.map_channel_to_platform(channel) or channel
        q = q.filter(IndexMonitorRecord.channel == ch)
    if publication_id.strip().isdigit():
        q = q.filter(IndexMonitorRecord.publication_id == int(publication_id))
    return [effect_monitor.monitor_dict(r) for r in q.limit(300).all()]


@app.delete("/api/effect/monitor/{mid}", status_code=204)
def delete_monitor_record(mid: int, db: Session = Depends(get_db)):
    rec = db.get(IndexMonitorRecord, mid)
    if not rec:
        raise HTTPException(404, "收录监测记录不存在")
    db.delete(rec)
    db.commit()


# ---------------------------------------------------------------- 统计

@app.get("/api/stats")
def get_stats(db: Session = Depends(get_db)):
    total_products = db.scalar(select(func.count(Product.id))) or 0
    rows = db.execute(select(Product.status, func.count(Product.id)).group_by(Product.status)).all()
    by_status = {r[0]: r[1] for r in rows}
    params_total = db.scalar(select(func.count(ProductParam.id))) or 0
    params_verified = db.scalar(select(func.count(ProductParam.id)).where(ProductParam.verified.is_(True))) or 0
    jobs_total = db.scalar(select(func.count(CollectionJob.id))) or 0
    jobs_running = db.scalar(
        select(func.count(CollectionJob.id)).where(CollectionJob.status.in_(["pending", "running"]))
    ) or 0
    questions_total = db.scalar(select(func.count(UserQuestion.id))) or 0
    questions_key = db.scalar(select(func.count(UserQuestion.id)).where(UserQuestion.is_key.is_(True))) or 0
    ai_runs_total = db.scalar(select(func.count(AiAnalysisRun.id))) or 0
    articles_total = db.scalar(select(func.count(ContentArticle.id))) or 0
    articles_pending = db.scalar(
        select(func.count(ContentArticle.id)).where(ContentArticle.status == "pending_review")
    ) or 0
    publications_total = db.scalar(select(func.count(ContentPublication.id))) or 0
    publications_published = db.scalar(
        select(func.count(ContentPublication.id)).where(ContentPublication.status == "published")
    ) or 0
    params_conflict = db.scalar(select(func.count(ProductParam.id)).where(ProductParam.conflict_flag.is_(True))) or 0
    gap_tasks_open = db.scalar(select(func.count(DataGapTask.id)).where(DataGapTask.status == "open")) or 0
    monitor_total = db.scalar(select(func.count(IndexMonitorRecord.id))) or 0
    return {
        "params_conflict": params_conflict,
        "gap_tasks_open": gap_tasks_open,
        "monitor_records_total": monitor_total,
        "products_total": total_products,
        "products_by_status": by_status,
        "params_total": params_total,
        "params_verified": params_verified,
        "jobs_total": jobs_total,
        "jobs_running": jobs_running,
        "questions_total": questions_total,
        "questions_key": questions_key,
        "ai_runs_total": ai_runs_total,
        "articles_total": articles_total,
        "articles_pending_review": articles_pending,
        "publications_total": publications_total,
        "publications_published": publications_published,
    }
