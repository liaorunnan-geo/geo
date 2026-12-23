# -*- coding: utf-8 -*-
"""GEO 商品知识库服务（模块一：商品信息采集与商品知识库管理）。

- 前端 SPA：app/static/（GET /）
- 采集 Agent：app/agent/（链接 / 文本 / PDF / Excel / 图片 → 提取 → 清洗 → 草稿入待核验）
- 存储：PostgreSQL（DATABASE_URL）；每条参数保留数据来源与测试条件，人工核验后入库
"""
import json
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import schemas, templates
from .agent import (
    ai_analyzer,
    content_writer,
    cover_maker,
    orchestrator,
    pipeline,
    publish_orchestrator,
    question_miner,
    skills,
)
from .db import Base, SessionLocal, engine, get_db
from .models import (
    AiAnalysisRun,
    AuditLog,
    CollectionJob,
    ContentArticle,
    ContentPublication,
    ContentReview,
    Product,
    ProductEvidence,
    ProductParam,
    UserQuestion,
    utcnow,
)

APP_VERSION = os.getenv("APP_VERSION", "0.6.0")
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
    Base.metadata.create_all(bind=engine)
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
                      "/api/content/review-queue", "/api/content/skills",
                      "/api/publish/tasks", "/api/publish/summary", "/api/stats"],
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


def param_dict(p: ProductParam) -> dict:
    return {
        "id": p.id, "product_id": p.product_id, "category": p.category, "key": p.key,
        "value": p.value, "unit": p.unit, "source": p.source, "source_url": p.source_url,
        "test_conditions": p.test_conditions, "verified": bool(p.verified),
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
    d = {
        "id": q.id, "product_id": q.product_id, "intent": q.intent, "question": q.question,
        "advantage": q.advantage or "", "rationale": q.rationale or "",
        "priority": q.priority or 0, "is_key": bool(q.is_key), "source": q.source or "",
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


def _upsert_basic_params(db: Session, product: Product, fields, source_label="人工录入"):
    """把商品基础字段同步为「基础信息」类参数，保证知识库完整。"""
    for field in fields:
        if field not in BASIC_FIELD_MAP:
            continue
        val = (getattr(product, field) or "").strip()
        if not val:
            continue
        cat, key = BASIC_FIELD_MAP[field]
        existing = next((x for x in product.params if x.category == cat and x.key == key), None)
        if existing:
            existing.value = val
        else:
            db.add(ProductParam(
                product_id=product.id, category=cat, key=key, value=val,
                unit="元" if field == "price" else "", source=source_label,
                test_conditions="", verified=False,
            ))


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
            setattr(p, field, val[:200] if field == "name" else val[:120])
            changed.append(field)
    if changed:
        _upsert_basic_params(db, p, changed, source_label="人工修改")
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
    prm = ProductParam(
        product_id=p.id, category=cat, key=key[:128], value=(body.value or "").strip(),
        unit=(body.unit or "").strip()[:32], source=(body.source or "").strip(),
        source_url=(body.source_url or "").strip()[:1024], test_conditions=(body.test_conditions or "").strip(),
        verified=False,
    )
    db.add(prm)
    db.commit()
    db.refresh(prm)
    return param_dict(prm)


@app.patch("/api/params/{param_id}")
def update_param(param_id: int, body: schemas.ParamUpdate, db: Session = Depends(get_db)):
    prm = db.get(ProductParam, param_id)
    if not prm:
        raise HTTPException(404, "参数不存在")
    for field in ("category", "key", "value", "unit", "source", "source_url", "test_conditions"):
        val = getattr(body, field)
        if val is not None:
            val = val.strip()
            if field == "key" and not val:
                raise HTTPException(400, "参数名不能为空")
            if field == "category" and val not in templates.CATEGORIES:
                raise HTTPException(400, "category 非法")
            setattr(prm, field, val[:128] if field == "key" else val)
    if body.verified is not None:
        prm.verified = bool(body.verified)
    db.commit()
    db.refresh(prm)
    return param_dict(prm)


@app.delete("/api/params/{param_id}", status_code=204)
def delete_param(param_id: int, db: Session = Depends(get_db)):
    prm = db.get(ProductParam, param_id)
    if not prm:
        raise HTTPException(404, "参数不存在")
    db.delete(prm)
    db.commit()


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
    return {
        "product_id": pid,
        "total": len(qs),
        "key_count": sum(1 for q in qs if q.is_key),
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
    is_key = bool(body.is_key)
    if is_key:
        _ensure_key_capacity(db, pid)
    q = UserQuestion(
        product_id=pid, intent=intent, question=qtext[:300],
        advantage=(body.advantage or "").strip()[:300], rationale=(body.rationale or "").strip()[:300],
        priority=max(0, min(100, int(body.priority or 60))), is_key=is_key, source="manual",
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
def list_all_questions(intent: str = "", key_only: bool = False, product_id: str = "", db: Session = Depends(get_db)):
    query = db.query(UserQuestion, Product.name).join(Product, UserQuestion.product_id == Product.id)
    if intent:
        query = query.filter(UserQuestion.intent == intent)
    if key_only:
        query = query.filter(UserQuestion.is_key.is_(True))
    if product_id.strip().isdigit():
        query = query.filter(UserQuestion.product_id == int(product_id))
    rows = query.all()
    qs = [question_dict(q, name) for q, name in rows]
    qs.sort(key=lambda d: (d["product_id"], 0 if d["is_key"] else 1,
                           _INTENT_ORDER.get(d["intent"], 99), -d["priority"], d["id"]))
    return qs


# ---------------------------------------------------------------- AI 推荐分析（模块三）

def _j(s, default):
    try:
        return json.loads(s) if s else default
    except Exception:
        return default


def ai_run_dict(r: AiAnalysisRun) -> dict:
    return {
        "id": r.id, "product_id": r.product_id, "engine": r.engine,
        "question": r.question_text, "answer": r.answer_text,
        "search_enabled": bool(r.search_enabled),
        "recommendations": _j(r.recommendations_json, []),
        "why": _j(r.why_json, []),
        "citations": _j(r.citations_json, []),
        "evidence": _j(r.evidence_json, []),
        "brands": _j(r.brands_json, []),
        "our_mentioned": bool(r.our_mentioned),
        "our_comment": r.our_comment or "",
        "missing_info": _j(r.missing_info_json, []),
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
    analysis = ai_analyzer.analyze(engine, question, answer, citations_in, product)
    brands = analysis.get("brands") or sorted({r["brand"] for r in analysis["recommendations"] if r.get("brand")})
    run = AiAnalysisRun(
        product_id=product.id if product else None,
        question_text=question[:2000], engine=engine[:32], search_enabled=True,
        answer_text=answer,
        recommendations_json=json.dumps(analysis["recommendations"], ensure_ascii=False),
        why_json=json.dumps(analysis["why"], ensure_ascii=False),
        citations_json=json.dumps(analysis["citations"], ensure_ascii=False),
        evidence_json=json.dumps(analysis["evidence"], ensure_ascii=False),
        brands_json=json.dumps(brands, ensure_ascii=False),
        our_mentioned=bool(analysis["our_mentioned"]),
        our_comment=analysis.get("our_comment") or "",
        missing_info_json=json.dumps(analysis["missing_info"], ensure_ascii=False),
        analysis_json=json.dumps(analysis, ensure_ascii=False),
        source="browser",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return ai_run_dict(run)


@app.get("/api/ai-analysis/runs")
def list_ai_runs(product_id: str = "", engine: str = "", db: Session = Depends(get_db)):
    query = db.query(AiAnalysisRun).order_by(AiAnalysisRun.id.desc())
    if product_id.strip().isdigit():
        query = query.filter(AiAnalysisRun.product_id == int(product_id))
    if engine:
        query = query.filter(AiAnalysisRun.engine == engine)
    return [ai_run_dict(r) for r in query.limit(200).all()]


@app.get("/api/ai-analysis/summary")
def ai_summary(product_id: str = "", db: Session = Depends(get_db)):
    query = db.query(AiAnalysisRun)
    if product_id.strip().isdigit():
        query = query.filter(AiAnalysisRun.product_id == int(product_id))
    runs = query.all()
    engines, brand_c, model_c, site_c, missing_c = {}, {}, {}, {}, {}
    mentioned = 0
    for r in runs:
        engines[r.engine] = engines.get(r.engine, 0) + 1
        if r.our_mentioned:
            mentioned += 1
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
        for m in _j(r.missing_info_json, []):
            key = m[:60]
            if key:
                missing_c[key] = missing_c.get(key, 0) + 1

    def top(counter, n=12):
        return sorted(({"name": k, "count": v} for k, v in counter.items()), key=lambda x: -x["count"])[:n]

    return {
        "runs_total": len(runs),
        "engines": engines,
        "our_mentioned": mentioned,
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
    d = {
        "id": a.id, "product_id": a.product_id, "product_name": product_name or "",
        "persona": a.persona, "persona_label": a.persona_label or "",
        "platform": a.platform, "platform_label": a.platform_label or "",
        "title": a.title or "", "body": a.body or "",
        "tags": _j(a.tags_json, []), "summary": a.summary or "",
        "word_count": a.word_count or 0, "source": a.source or "llm",
        "status": a.status or "pending_review", "meta": _j(a.meta_json, {}),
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
def content_recommend(persona: str = "general", custom_persona: str = ""):
    """人群 → 平台推荐（Agent 的平台匹配步骤；纯规则，可重复调用）。"""
    if persona != "custom" and persona not in templates.PERSONA_MAP:
        raise HTTPException(400, f"persona 仅支持：{'/'.join(templates.PERSONA_MAP)} / custom")
    if persona == "custom" and not custom_persona.strip():
        raise HTTPException(400, "自定义人群请填写 custom_persona 描述")
    return content_writer.recommend_platforms(persona, custom_persona)


@app.post("/api/products/{pid}/content/generate", status_code=201)
def generate_content(
    pid: int, body: schemas.ContentGenerateRequest, background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    p = _get_product_or_404(db, pid)
    if not any((x.category or "") != "基础信息" for x in p.params):
        raise HTTPException(400, "商品知识库只有基础信息，请先补充技术参数 / 功能等参数再生成文章")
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
        rec = content_writer.recommend_platforms(persona, custom)
        platform_auto = True
        top = rec.get("top") or {}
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
    changed = False
    if body.title is not None:
        t = body.title.strip()
        if not t:
            raise HTTPException(400, "标题不能为空")
        t = t[:150]
        if t != (a.title or ""):
            a.title = t
            changed = True
    if body.body is not None:
        b = body.body.strip()
        if not b:
            raise HTTPException(400, "正文不能为空")
        if b != (a.body or ""):
            a.body = b
            a.word_count = content_writer._count_words(b)
            changed = True
    if body.tags is not None:
        tags = []
        for x in body.tags:
            s = str(x or "").strip().lstrip("#").strip()
            if s and s not in tags:
                tags.append(s[:40])
        tags = tags[:10]
        if tags != _j(a.tags_json, []):
            a.tags_json = json.dumps(tags, ensure_ascii=False)
            changed = True
    if body.summary is not None:
        s = body.summary.strip()[:300]
        if s != (a.summary or ""):
            a.summary = s
            changed = True
    # 审核通过/驳回后若修改了内容 → 自动重新进入「待人工审核」队列，不能绕过审核
    if changed and a.status in ("approved", "rejected"):
        _enter_review_queue(db, a, "系统", "内容修改后自动重新提交人工审核", action="resubmit")
        # 内容变化后待发布任务失效：自动取消，避免浏览器子Agent 发布旧稿
        now_c = utcnow()
        pubs = (db.query(ContentPublication)
                .filter(ContentPublication.article_id == a.id, ContentPublication.status == "queued").all())
        for pub in pubs:
            pub.status = "canceled"
            pub.result_note = "文章内容修改并重新进入人工审核，原发布任务自动取消"
            pub.finished_at = now_c
            pm = _j(pub.meta_json, {})
            be = pm.get("browser_execution") if isinstance(pm.get("browser_execution"), dict) else {}
            be.update({"status": "canceled", "finished_at": _iso(now_c), "note": pub.result_note})
            pm["browser_execution"] = be
            pub.meta_json = json.dumps(pm, ensure_ascii=False)
    db.commit()
    db.refresh(a)
    p = db.get(Product, a.product_id)
    return article_dict(a, p.name if p else "")


@app.post("/api/content/articles/{aid}/review")
def review_article(aid: int, body: schemas.ContentReviewRequest, db: Session = Depends(get_db)):
    """人工审核动作：approve 通过 / reject 驳回（必填意见）/ resubmit 驳回后重新提交。"""
    a = _get_article_or_404(db, aid)
    action = (body.action or "").strip()
    reviewer = (body.reviewer or "").strip()[:60] or "人工审核员"
    note = (body.note or "").strip()[:1000]
    now = utcnow()

    if action == "approve":
        if a.status != "pending_review":
            raise HTTPException(400, f"仅「待人工审核」的文章可以通过审核（当前状态：{a.status}）")
        a.status = "approved"
        detail = note or "人工审核通过"
        rec = ContentReview(article_id=a.id, action="approve", reviewer=reviewer, note=detail, created_at=now)
        db.add(rec)
        _set_review_meta(a, "approved", reviewer, detail, now)
    elif action == "reject":
        if a.status != "pending_review":
            raise HTTPException(400, f"仅「待人工审核」的文章可以驳回（当前状态：{a.status}）")
        if not note:
            raise HTTPException(400, "驳回必须填写审核意见（原因），便于修改或重新生成")
        a.status = "rejected"
        rec = ContentReview(article_id=a.id, action="reject", reviewer=reviewer, note=note, created_at=now)
        db.add(rec)
        _set_review_meta(a, "rejected", reviewer, note, now)
    elif action == "resubmit":
        if a.status != "rejected":
            raise HTTPException(400, "仅「已驳回」的文章可以重新提交审核（修改内容也会自动重新提交）")
        _enter_review_queue(db, a, reviewer, note or "修改后重新提交人工审核", action="resubmit")
    else:
        raise HTTPException(400, "action 仅支持 approve / reject / resubmit")

    db.commit()
    db.refresh(a)
    p = db.get(Product, a.product_id)
    return article_dict(a, p.name if p else "")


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
        "claimed_at": _iso(p.claimed_at), "finished_at": _iso(p.finished_at),
        "created_at": _iso(p.created_at), "updated_at": _iso(p.updated_at),
    }


def _get_publication_or_404(db: Session, pub_id: int) -> ContentPublication:
    p = db.get(ContentPublication, pub_id)
    if not p:
        raise HTTPException(404, "发布任务不存在")
    return p


@app.post("/api/content/articles/{aid}/publish", status_code=201)
def create_publication(aid: int, body: schemas.PublishCreate, db: Session = Depends(get_db)):
    """发布主 Agent 生成发布任务：仅人工审核通过的文章可发布；同步完成预检/发布包/技能选择与浏览器计划。"""
    a = _get_article_or_404(db, aid)
    if a.status != "approved":
        cur = {"pending_review": "待人工审核", "rejected": "已驳回"}.get(a.status, a.status)
        raise HTTPException(400, f"仅人工审核通过（approved）的文章可以发布，当前状态：{cur}；请先到「内容生产」完成人工审核")
    platform = (body.platform or a.platform or "").strip()
    if platform not in templates.PLATFORM_MAP:
        raise HTTPException(400, f"platform 仅支持：{'/'.join(templates.PLATFORM_MAP)}")
    disabled_reason = publish_orchestrator.platform_disabled_reason(platform)
    if disabled_reason:
        raise HTTPException(400, f"平台「{templates.PLATFORM_MAP[platform]['name']}」已停用发布：{disabled_reason}")
    if platform not in publish_orchestrator.PUBLISH_PLAYBOOKS:
        raise HTTPException(400, f"平台「{templates.PLATFORM_MAP[platform]['name']}」暂未配置浏览器发布剧本")
    existing = (db.query(ContentPublication)
                .filter(ContentPublication.article_id == a.id, ContentPublication.platform == platform,
                        ContentPublication.status.in_(["queued", "processing", "published"]))
                .order_by(ContentPublication.id.desc()).first())
    if existing:
        st = publish_orchestrator.KIND_LABELS.get(existing.status, existing.status)
        raise HTTPException(400, f"该文章在「{existing.platform_label}」已有发布任务 #{existing.id}（{st}），请勿重复创建")
    account = (body.account or "").strip()[:120]
    try:
        data = publish_orchestrator.prepare_publication(a, platform, account)
    except ValueError as e:
        raise HTTPException(400, str(e))
    pub = ContentPublication(
        article_id=a.id, platform=platform, platform_label=templates.PLATFORM_MAP[platform]["name"],
        account=account, status="queued",
        skill_id=data["skill_id"], skill_name=data["skill_name"],
        preflight_json=json.dumps(data["preflight"], ensure_ascii=False),
        plan_json=json.dumps(data["plan"], ensure_ascii=False),
        meta_json=json.dumps(data["meta"], ensure_ascii=False),
    )
    db.add(pub)
    db.commit()
    db.refresh(pub)
    return publication_dict(pub)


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


@app.post("/api/publish/tasks/{pub_id}/claim")
def claim_publication_task(pub_id: int, body: schemas.PublishClaim, db: Session = Depends(get_db)):
    """浏览器发布子Agent 领取任务：queued → processing；已存草稿（draft_saved）的任务补齐封面/图片后可再次领取续发。"""
    p = _get_publication_or_404(db, pub_id)
    if p.status not in ("queued", "draft_saved"):
        st = publish_orchestrator.KIND_LABELS.get(p.status, p.status)
        raise HTTPException(400, f"仅待发布（queued）或已存草稿（draft_saved）任务可领取，当前任务 #{p.id} 状态：{st}")
    now = utcnow()
    p.status = "processing"
    p.worker = (body.worker or "").strip()[:120] or "browser-publisher-subagent"
    p.claimed_at = now
    meta = _j(p.meta_json, {})
    be = meta.get("browser_execution") if isinstance(meta.get("browser_execution"), dict) else {}
    be.update({"status": "processing", "worker": p.worker, "started_at": _iso(now)})
    meta["browser_execution"] = be
    p.meta_json = json.dumps(meta, ensure_ascii=False)
    db.commit()
    db.refresh(p)
    return publication_dict(p)


@app.post("/api/publish/tasks/{pub_id}/result")
def report_publication_result(pub_id: int, body: schemas.PublishResult, db: Session = Depends(get_db)):
    """浏览器发布子Agent 回填结果：published / draft_saved / failed，由发布结果回填子Agent 校验并落库。"""
    p = _get_publication_or_404(db, pub_id)
    if p.status not in ("queued", "processing", "draft_saved"):
        st = publish_orchestrator.KIND_LABELS.get(p.status, p.status)
        raise HTTPException(400, f"仅待发布/发布中/已存草稿的任务可回填结果，当前任务 #{p.id} 状态：{st}")
    status = (body.status or "").strip()
    if status not in ("published", "draft_saved", "failed"):
        raise HTTPException(400, "status 仅支持 published / draft_saved / failed")
    url, post_id = (body.url or "").strip()[:1024], (body.post_id or "").strip()[:128]
    note = (body.note or "").strip()[:1000]
    if status in ("published", "draft_saved") and not (url or note):
        raise HTTPException(400, "已发布 / 已存草稿请至少提供作品链接 url 或说明 note")
    if status == "failed" and not note:
        raise HTTPException(400, "发布失败请填写 note 说明失败原因")
    try:
        publish_orchestrator.record_result(p, status, url, post_id, note, (body.worker or "").strip(), body.evidence or [])
    except ValueError as e:
        raise HTTPException(400, str(e))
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
    return {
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
