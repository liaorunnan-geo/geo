# -*- coding: utf-8 -*-
"""采集 Agent 主流程（v0.7）：取文本 → 提取（LLM 优先 + 规则兜底；冲突标记不覆盖）→ 清洗 → 落库（草稿 + 待核验）。

v0.7：
- LLM 与规则提取同一（类别+参数名+测试条件）值不一致 → 两条候选均保留并标 conflict（待人工核验），禁止静默覆盖；
- 同参数多测试条件并存（低档噪声/高档噪声）；
- 落库保留 raw_unit、evidence_quote、source、source_url、test_conditions、extract_method；
- 版本历史写入 product_param_versions；
- 与商品已有参数同条件不同值 → 数据冲突检测（两条均标冲突、verified=False）。
"""
import json
import os
from datetime import datetime, timezone

from ..db import SessionLocal
from ..models import CollectionJob, Product, ProductEvidence, ProductParam, ProductParamVersion
from . import extractor, factlib, fetcher, llm, normalizer, parsers

UPLOADS_DIR = os.getenv("UPLOADS_DIR", "/srv/uploads")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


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
        _log(db, job, f"Excel 表格解析完成（{len(text)} 字）")
        return text, ""
    raise RuntimeError(f"不支持的输入类型：{it}")


def _conflict_detail(llm_p: dict, rule_p: dict) -> str:
    return json.dumps({
        "reason": "LLM 提取与规则提取冲突，待人工核验（未直接覆盖）",
        "candidates": [
            {"source": "llm", "value": llm_p.get("value"), "unit": llm_p.get("unit"),
             "raw_unit": llm_p.get("raw_unit"), "test_conditions": llm_p.get("test_conditions"),
             "evidence_quote": llm_p.get("evidence_quote")},
            {"source": "rule", "value": rule_p.get("value"), "unit": rule_p.get("unit"),
             "raw_unit": rule_p.get("raw_unit"), "test_conditions": rule_p.get("test_conditions"),
             "evidence_quote": rule_p.get("evidence_quote")},
        ],
    }, ensure_ascii=False)


def _mark_conflict(p: dict, detail: str, extract_method: str = None) -> dict:
    q = dict(p)
    q["conflict_flag"] = True
    q["verify_status"] = "conflict"
    q["conflict_detail"] = detail
    if extract_method:
        q["extract_method"] = extract_method
    return q


def _merge_extract(llm_res, rule_res):
    """LLM 结果 + 规则结果合并：同条件同值互补元数据；同条件不同值 → 两条都保留并标冲突。"""
    if not llm_res:
        return rule_res
    if not rule_res:
        out = dict(llm_res)
        out["params"] = [dict(p, extract_method=p.get("extract_method") or "llm") for p in (llm_res.get("params") or [])]
        return out
    llm_params = [dict(p) for p in (llm_res.get("params") or [])]
    rule_params = [dict(p, extract_method=p.get("extract_method") or "rule") for p in (rule_res.get("params") or [])]
    used = set()
    merged = []

    for lp in llm_params:
        lp.setdefault("extract_method", "llm")
        lk = str(lp.get("key") or "").strip()
        lcond = factlib.normalize_condition(lp.get("test_conditions") or "")
        matched_idx = None
        handled = False
        for idx, rp in enumerate(rule_params):
            if idx in used:
                continue
            if str(rp.get("key") or "").strip() != lk:
                continue
            rcond = factlib.normalize_condition(rp.get("test_conditions") or "")
            # 1) 同条件：比较值
            if lcond == rcond:
                same = factlib.values_equal(lp.get("value"), lp.get("unit"), rp.get("value"), rp.get("unit"))
                if same:
                    # 同值：用规则侧补全缺失元数据（raw_unit / evidence / condition / source_url）
                    for k in ("raw_unit", "evidence_quote", "source_url", "test_conditions"):
                        if not lp.get(k) and rp.get(k):
                            lp[k] = rp[k]
                    # 原始单位优先保留更「原文」的写法（如规则侧「瓦」优于 LLM 归一后的「W」）
                    if (rp.get("raw_unit") and rp["raw_unit"] != lp.get("raw_unit")
                            and factlib.normalize_unit(lp.get("raw_unit") or "") ==
                            factlib.normalize_unit(lp.get("unit") or "")):
                        lp["raw_unit"] = rp["raw_unit"]
                    if not lp.get("source") and rp.get("source"):
                        lp["source"] = rp["source"]
                    if lp.get("extract_method") == "llm":
                        lp["extract_method"] = "llm+rule"
                    used.add(idx)
                    matched_idx = idx
                else:
                    # 冲突：不覆盖，两条候选都保留并标 conflict
                    detail = _conflict_detail(lp, rp)
                    merged.append(_mark_conflict(lp, detail, "llm"))
                    merged.append(_mark_conflict(rp, detail, "rule"))
                    used.add(idx)
                    matched_idx = idx
                    handled = True
                break
            # 2) LLM 未给条件、规则有条件且值相同 → 采用规则条件（补全）
            if not lcond and rcond and factlib.values_equal(lp.get("value"), lp.get("unit"), rp.get("value"), rp.get("unit")):
                lp["test_conditions"] = rp.get("test_conditions")
                for k in ("raw_unit", "evidence_quote", "source_url"):
                    if not lp.get(k) and rp.get(k):
                        lp[k] = rp[k]
                if not lp.get("source") and rp.get("source"):
                    lp["source"] = rp["source"]
                lp["extract_method"] = "llm+rule"
                used.add(idx)
                matched_idx = idx
                break
        if not handled:
            merged.append(lp)

    for idx, rp in enumerate(rule_params):
        if idx not in used:
            merged.append(rp)

    product = dict(rule_res.get("product") or {})
    for k, v in (llm_res.get("product") or {}).items():
        if v:
            product[k] = v
    return {"product": product, "params": merged}


def _write_version(db, param: ProductParam, change_type: str, changed_by: str, change_note: str):
    v = ProductParamVersion(
        product_id=param.product_id, param_id=param.id, version=param.version or 1,
        category=param.category, key=param.key, value=param.value, unit=param.unit,
        raw_unit=param.raw_unit or "", source=param.source or "", source_url=param.source_url or "",
        test_conditions=param.test_conditions or "", evidence_quote=param.evidence_quote or "",
        verify_status=param.verify_status or "pending", conflict_flag=bool(param.conflict_flag),
        change_type=change_type, changed_by=changed_by, change_note=change_note,
    )
    db.add(v)


def _mark_db_conflicts(db, product: Product, new_param: ProductParam, existing_params: list) -> int:
    """同商品同（类别+参数名+归一化测试条件）不同值 → 标冲突（新参数与已有参数都标待核验）。"""
    def sig(p):
        return (p.category, p.key, factlib.normalize_condition(p.test_conditions or ""))

    n_sig = sig(new_param)
    conflicts = 0
    for ep in existing_params:
        if sig(ep) != n_sig:
            continue
        if factlib.values_equal(ep.value, ep.unit, new_param.value, new_param.unit):
            continue
        detail = json.dumps({
            "reason": "同参数同测试条件出现不同数值，待人工核验",
            "candidates": [
                {"source": "existing", "param_id": ep.id, "value": ep.value, "unit": ep.unit,
                 "test_conditions": ep.test_conditions},
                {"source": "new", "value": new_param.value, "unit": new_param.unit,
                 "test_conditions": new_param.test_conditions, "extract_method": new_param.extract_method},
            ],
        }, ensure_ascii=False)
        if not ep.conflict_flag or ep.verify_status != "conflict":
            ep.conflict_flag = True
            ep.verify_status = "conflict"
            ep.verified = False
            ep.conflict_detail = detail
            ep.version = (ep.version or 1) + 1
            _write_version(db, ep, "update", "conflict_detector", "检测到同条件不同值的数据冲突，标记待人工核验")
        new_param.conflict_flag = True
        new_param.verify_status = "conflict"
        new_param.verified = False
        new_param.conflict_detail = detail
        conflicts += 1
    return conflicts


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
                conflict_n = sum(1 for p in (extracted.get("params") or []) if p.get("conflict_flag"))
                if conflict_n:
                    _log(db, job, f"LLM 与规则提取存在冲突：{conflict_n} 条候选标记待人工核验（未覆盖）")
            else:
                extracted = rule_res
                _log(db, job, f"规则提取完成（{len(extracted.get('params') or [])} 条）")

        params = normalizer.normalize_params(extracted.get("params"))
        _log(db, job, f"清洗标准化完成，有效参数 {len(params)} 条"
                      f"（含多测试条件/冲突候选，原始单位/证据已保留）")
        if not params:
            _log(db, job, "⚠ 未提取到任何参数：源文本可能不含规格信息，建议人工补充或换来源")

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
                name=name[:200], brand=str(pinfo.get("brand") or "")[:120],
                model=str(pinfo.get("model") or "")[:120], category="电风扇",
                price=str(pinfo.get("price") or "")[:60],
                release_date=str(pinfo.get("release_date") or "")[:60], status="draft",
            )
            db.add(product)
            db.flush()
            job.product_id = product.id
            _log(db, job, f"创建商品草稿 #{product.id}：{product.name}")
        else:
            _log(db, job, f"结果追加到已有商品 #{product.id}")

        added, conflicts, skipped = 0, 0, 0
        for p in params:
            # 精确重复（同类别+参数名+条件+值+单位）跳过
            dup = False
            for ep in product.params:
                if (ep.category, ep.key, factlib.normalize_condition(ep.test_conditions or "")) != \
                        (p["category"], p["key"], factlib.normalize_condition(p["test_conditions"] or "")):
                    continue
                if factlib.values_equal(ep.value, ep.unit, p["value"], p["unit"]):
                    dup = True
                    break
            if dup:
                skipped += 1
                continue
            newp = ProductParam(
                product_id=product.id, category=p["category"], key=p["key"], value=p["value"],
                unit=p["unit"], raw_unit=p.get("raw_unit") or p["unit"],
                source=p["source"], source_url=p.get("source_url") or "",
                test_conditions=p["test_conditions"], evidence_quote=p.get("evidence_quote") or "",
                extract_method=p.get("extract_method") or "rule",
                verified=False, verify_status="conflict" if p.get("conflict_flag") else "pending",
                conflict_flag=bool(p.get("conflict_flag")),
                conflict_detail=p.get("conflict_detail") or "", version=1,
            )
            db.add(newp)
            db.flush()
            _write_version(db, newp, "create", "collector", f"采集任务 #{job.id} 提取")
            conflicts += _mark_db_conflicts(db, product, newp, [x for x in product.params if x.id != newp.id])
            added += 1

        # 证据落档
        if job.input_type == "url":
            db.add(ProductEvidence(
                product_id=product.id, type="商品链接",
                title=(title or job.input_summary)[:200], url=job.input_summary, note="采集 Agent 抓取",
            ))
            if not any(x.category == "证明材料" and x.key == "商品链接" for x in product.params):
                lp = ProductParam(
                    product_id=product.id, category="证明材料", key="商品链接",
                    value=job.input_summary, unit="", raw_unit="", source="采集输入",
                    source_url=job.input_summary, test_conditions="", evidence_quote="采集输入链接",
                    extract_method="rule", verified=False, verify_status="pending", version=1,
                )
                db.add(lp)
                db.flush()
                _write_version(db, lp, "create", "collector", f"采集任务 #{job.id} 商品链接")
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
        _log(db, job, f"完成：新增 {added} 条参数（跳过重复 {skipped} 条；数据冲突 {conflicts} 条）等待人工核验；"
                      f"每条参数保留原始单位、测试条件、数据来源与原文证据")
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
