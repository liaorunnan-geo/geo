# -*- coding: utf-8 -*-
"""采集 Agent 主流程：取文本 → 提取（LLM 优先，规则兜底）→ 清洗 → 落库（草稿 + 待核验）。"""
import os
from datetime import datetime

from ..db import SessionLocal
from ..models import CollectionJob, Product, ProductEvidence, ProductParam
from . import extractor, fetcher, llm, normalizer, parsers

UPLOADS_DIR = os.getenv("UPLOADS_DIR", "/srv/uploads")


def _now() -> datetime:
    return datetime.utcnow()


def _log(db, job, msg: str):
    job.log = (job.log or "") + f"[{_now().strftime('%H:%M:%S')}] {msg}\n"
    db.commit()


def _get_text(db, job):
    """按输入类型取文本，返回 (text, title)。"""
    it = job.input_type
    if it == "url":
        info = fetcher.fetch_url(job.input_value)
        _log(db, job, f"网页抓取成功：{info['title'] or job.input_value}（正文 {len(info['text'])} 字）")
        return info["text"], info["title"]
    if it == "text":
        return job.input_value or "", ""
    if it == "pdf":
        text = parsers.pdf_to_text(job.input_value)
        _log(db, job, f"PDF 解析完成（{len(text)} 字）")
        return text, ""
    if it == "excel":
        text = parsers.excel_to_text(job.input_value)
        _log(db, job, f"表格解析完成（{len(text)} 字）")
        return text, ""
    raise RuntimeError(f"不支持的输入类型：{it}")


def _merge_extract(llm_res, rule_res):
    """LLM 结果为主，规则结果补齐 LLM 漏掉的参数。"""
    if not llm_res:
        return rule_res
    if not rule_res:
        return llm_res
    params = list(llm_res.get("params") or [])
    have = {(p["category"], p["key"]) for p in params}
    for p in rule_res.get("params") or []:
        if (p["category"], p["key"]) not in have:
            params.append(p)
    product = dict(rule_res.get("product") or {})
    product.update({k: v for k, v in (llm_res.get("product") or {}).items() if v})
    return {"product": product, "params": params}


def run_job(job_id: int):
    db = SessionLocal()
    job = db.get(CollectionJob, job_id)
    if not job:
        db.close()
        return
    try:
        job.status = "running"
        db.commit()
        _log(db, job, f"开始处理（{job.input_type}）：{job.input_summary}")

        title = ""
        if job.input_type == "image":
            if not llm.llm_configured():
                raise RuntimeError(
                    "未配置多模态 LLM（服务器 .env 的 LLM_API_KEY 为空），图片无法自动识别；"
                    "请改用「粘贴文本」或上传说明书 PDF / Excel"
                )
            _log(db, job, "调用多模态 LLM 识别图片…")
            extracted = llm.llm_vision_extract(job.input_value)
        else:
            text, title = _get_text(db, job)
            if not text.strip():
                raise RuntimeError("输入文本为空，无可提取内容")
            extracted = None
            if llm.llm_configured():
                try:
                    extracted = llm.llm_extract(text)
                    _log(db, job, f"LLM 结构化提取完成（{len(extracted.get('params') or [])} 条）")
                except Exception as e:
                    _log(db, job, f"LLM 提取失败，回退规则提取：{e}")
                    extracted = None
            rule_res = extractor.extract(text)
            if extracted:
                extracted = _merge_extract(extracted, rule_res)
            else:
                extracted = rule_res
                _log(db, job, f"规则提取完成（{len(extracted.get('params') or [])} 条）")

        params = normalizer.normalize_params(extracted.get("params"))
        _log(db, job, f"清洗标准化完成，有效参数 {len(params)} 条")
        if not params:
            _log(db, job, "⚠ 未提取到任何参数：源文本可能不含规格信息，建议人工补充或换来源")

        # 落库：新建草稿商品或追加到已有商品
        product = db.get(Product, job.product_id) if job.product_id else None
        pinfo = extracted.get("product") or {}
        if not product:
            name = str(pinfo.get("name") or title or "").strip()
            if not name:
                name = " ".join(
                    x for x in (str(pinfo.get("brand") or "").strip(), str(pinfo.get("model") or "").strip()) if x
                )
            if not name:
                name = "未命名商品-" + _now().strftime("%m%d%H%M")
            product = Product(
                name=name[:200],
                brand=str(pinfo.get("brand") or "")[:120],
                model=str(pinfo.get("model") or "")[:120],
                category="电风扇",
                price=str(pinfo.get("price") or "")[:60],
                release_date=str(pinfo.get("release_date") or "")[:60],
                status="draft",
            )
            db.add(product)
            db.flush()
            job.product_id = product.id
            _log(db, job, f"创建商品草稿 #{product.id}：{product.name}")
        else:
            _log(db, job, f"结果追加到已有商品 #{product.id}")

        existing = {(p.category, p.key) for p in product.params}
        added = 0
        for p in params:
            if (p["category"], p["key"]) in existing:
                continue
            db.add(ProductParam(
                product_id=product.id,
                category=p["category"], key=p["key"], value=p["value"], unit=p["unit"],
                source=p["source"], test_conditions=p["test_conditions"], verified=False,
            ))
            existing.add((p["category"], p["key"]))
            added += 1

        # 证据落档
        if job.input_type == "url":
            db.add(ProductEvidence(
                product_id=product.id, type="商品链接",
                title=(title or job.input_summary)[:200], url=job.input_summary, note="采集 Agent 抓取",
            ))
            if ("证明材料", "商品链接") not in existing:
                db.add(ProductParam(
                    product_id=product.id, category="证明材料", key="商品链接",
                    value=job.input_summary, unit="", source="采集输入", test_conditions="", verified=False,
                ))
                existing.add(("证明材料", "商品链接"))
                added += 1
        elif job.input_type in ("pdf", "excel", "image"):
            ev_type = {"pdf": "产品说明书", "excel": "规格表", "image": "宣传图片"}[job.input_type]
            db.add(ProductEvidence(
                product_id=product.id, type=ev_type,
                title=(job.input_summary or os.path.basename(job.input_value))[:200],
                note=f"上传文件（{job.input_type}）",
            ))

        db.commit()
        job.status = "success"
        job.finished_at = _now()
        _log(db, job, f"完成：新增 {added} 条参数，等待人工核验（每条参数带数据来源；原文未写测试条件的已留空）")
    except Exception as e:
        db.rollback()
        job = db.get(CollectionJob, job_id)
        if job:
            job.status = "failed"
            job.finished_at = _now()
            job.log = (job.log or "") + f"[{_now().strftime('%H:%M:%S')}] 失败：{e}\n"
            db.commit()
    finally:
        db.close()
