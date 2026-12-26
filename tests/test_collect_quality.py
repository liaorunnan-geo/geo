# -*- coding: utf-8 -*-
"""一、商品信息采集模块回归测试（extractor / normalizer / pipeline）。"""
import json

import pytest

from app.agent import extractor, normalizer, pipeline, llm
from conftest import add_param, create_product


def _by_key(res, key):
    return [p for p in res["params"] if p["key"] == key]


def test_feature_negation_not_extracted_as_supported():
    # 1.1 「不支持遥控」不能提取为支持
    res = extractor.extract("某风扇\n不支持遥控\n无定时\n不具备摇头\n智能控制：不支持\n")
    feats = {p["key"]: p["value"] for p in res["params"] if p["category"] == "产品功能"}
    assert feats.get("遥控") == "不支持"
    assert feats.get("定时") == "不支持"
    assert feats.get("摇头") == "不支持"
    assert feats.get("智能控制") == "不支持"
    assert all(v != "支持" for v in feats.values())

    # 正向表述仍提取为支持
    res2 = extractor.extract("某风扇\n支持遥控\n支持定时\n")
    feats2 = {p["key"]: p["value"] for p in res2["params"] if p["category"] == "产品功能"}
    assert feats2.get("遥控") == "支持"
    assert feats2.get("定时") == "支持"


def test_price_not_confused_with_electricity_fee_or_discount():
    # 1.2 电费不能被识别为售价
    r1 = extractor.extract("某风扇\n一个夏天电费0.69元\n")
    assert "price" not in r1["product"]
    assert not _by_key(r1, "售价")

    # 电费 + 优惠 + 原价 + 售价 → 售价取 199
    text = "美的测试扇\n原价299元，售价199元\n优惠50元\n一个夏天电费0.69元\n"
    r2 = extractor.extract(text)
    assert r2["product"]["price"] == "199"
    sale = _by_key(r2, "售价")[0]
    assert sale["value"] == "199"

    # 活动价优先于原价/优惠
    r3 = extractor.extract("原价299元 优惠50元 活动价179元 电费0.69元")
    assert r3["product"]["price"] == "179"

    # 价格区间保留为区间，不拼接
    r4 = extractor.extract("售价199-299元")
    assert r4["product"]["price"] == "199-299"


def test_total_gears_vs_test_gear():
    # 1.3 「1档噪声26.6dB，共12档」→ 总档位 12 档，而不是 1 档
    res = extractor.extract("某风扇\n1档噪声26.6dB，共12档\n")
    gears = _by_key(res, "风速档位")
    assert len(gears) == 1 and gears[0]["value"] == "12档"
    noise = _by_key(res, "噪声")[0]
    assert noise["value"] == "26.6"
    assert noise["test_conditions"] == "1档"

    # 只有测试档位、没有总数 → 不提取风速档位
    res2 = extractor.extract("某风扇\n1档噪声26.6dB\n")
    assert not _by_key(res2, "风速档位")

    # 其他总档位写法
    assert _by_key(extractor.extract("风速档位：8档"), "风速档位")[0]["value"] == "8档"
    assert _by_key(extractor.extract("8档风速可调"), "风速档位")[0]["value"] == "8档"


def test_raw_unit_test_conditions_source_and_evidence_preserved():
    # 1.4 原始单位 / 测试条件 / 数据来源 / 原文证据
    text = "某风扇\n额定功率 50 瓦\n噪声 26.6 分贝（1档，距风扇1米处测量）\n"
    res = extractor.extract(text)
    power = _by_key(res, "功率")[0]
    assert power["unit"] == "W"
    assert power["raw_unit"] == "瓦"
    assert power["evidence_quote"]
    assert "原文摘录" in power["source"]

    noise = _by_key(res, "噪声")[0]
    assert noise["unit"] == "dB"
    assert noise["raw_unit"] == "分贝"
    assert "1档" in noise["test_conditions"]
    assert "1米" in noise["test_conditions"]
    assert noise["evidence_quote"]

    # normalizer 保留这些字段
    norm = normalizer.normalize_params(res["params"])[0]
    for k in ("raw_unit", "evidence_quote", "source", "test_conditions", "unit"):
        assert k in norm


def test_multiple_test_conditions_not_deduped():
    # 1.5 低档噪声 26dB / 高档噪声 55dB 必须并存
    res = extractor.extract("某风扇\n低档噪声26dB，高档噪声55dB\n")
    noises = _by_key(res, "噪声")
    assert len(noises) == 2
    assert {(n["value"], n["test_conditions"]) for n in noises} == {("26", "低档"), ("55", "高档")}

    norm = normalizer.normalize_params(res["params"])
    norm_noises = [p for p in norm if p["key"] == "噪声"]
    assert len(norm_noises) == 2

    # 完全相同的重复项才去重
    dup = normalizer.normalize_params(noises + [dict(noises[0])])
    assert len([p for p in dup if p["key"] == "噪声"]) == 2


def test_llm_rule_conflict_kept_and_marked_not_overwritten():
    # 1.6 同一（类别+参数名+条件）LLM 与规则值不同 → 两条都留、标冲突，禁止覆盖
    llm_res = {"product": {"name": "某风扇", "brand": "美的"}, "params": [
        {"category": "技术参数", "key": "功率", "value": "45", "unit": "W", "raw_unit": "W",
         "source": "模型", "evidence_quote": "功率45W", "test_conditions": "", "extract_method": "llm"},
    ]}
    rule_res = {"product": {"name": "某风扇", "brand": "美的"}, "params": [
        {"category": "技术参数", "key": "功率", "value": "50", "unit": "W", "raw_unit": "瓦",
         "source": "原文摘录：功率50W", "evidence_quote": "功率50W", "test_conditions": "", "extract_method": "rule"},
    ]}
    merged = pipeline._merge_extract(llm_res, rule_res)
    powers = [p for p in merged["params"] if p["key"] == "功率"]
    assert len(powers) == 2
    assert {p["value"] for p in powers} == {"45", "50"}
    assert all(p["conflict_flag"] for p in powers)
    assert all(p["extract_method"] in ("llm", "rule") for p in powers)
    detail = json.loads(powers[0]["conflict_detail"])
    assert detail["reason"]
    assert len(detail["candidates"]) == 2

    # 相同值不冲突，仅补全元数据
    llm_same = json.loads(json.dumps(llm_res))
    llm_same["params"][0]["value"] = "50"
    llm_same["params"][0]["unit"] = "W"
    merged2 = pipeline._merge_extract(llm_same, rule_res)
    powers2 = [p for p in merged2["params"] if p["key"] == "功率"]
    assert len(powers2) == 1
    assert not powers2[0].get("conflict_flag")
    assert powers2[0]["raw_unit"] == "瓦"


def test_collect_pipeline_end_to_end(client, monkeypatch):
    """采集 API 集成：多条件噪声、原始单位、否定功能、档位、冲突候选落库。"""
    text = (
        "美的 FSA40XE 落地扇\n"
        "售价199元\n"
        "一个夏天电费0.69元\n"
        "不支持遥控\n"
        "1档噪声26.6dB，共12档\n"
        "低档噪声26dB，高档噪声55dB\n"
        "额定功率 50 瓦\n"
    )
    r = client.post("/api/collect", json={"input_type": "text", "value": text})
    assert r.status_code == 201, r.text
    job = client.get(f"/api/jobs/{r.json()['id']}").json()
    assert job["status"] == "success", job["log"]
    pid = job["product_id"]
    detail = client.get(f"/api/products/{pid}").json()
    assert detail["price"] == "199"
    params = detail["params"]
    noises = [p for p in params if p["key"] == "噪声"]
    assert len(noises) == 3  # 1档26.6 / 低档26 / 高档55
    assert {(p["value"], p["test_conditions"]) for p in noises} == {
        ("26.6", "1档"), ("26", "低档"), ("55", "高档")}
    gears = [p for p in params if p["key"] == "风速档位"]
    assert len(gears) == 1 and gears[0]["value"] == "12档"
    remote = [p for p in params if p["key"] == "遥控"][0]
    assert remote["value"] == "不支持"
    power = [p for p in params if p["key"] == "功率"][0]
    assert power["unit"] == "W" and power["raw_unit"] == "瓦" and power["evidence_quote"]
    # 所有采集参数默认待核验、版本 1、带原文证据
    for p in params:
        assert p["verified"] is False
        assert p["version"] == 1
        assert p["evidence_quote"]
        assert p["source"]


def test_collect_llm_conflict_marks_db_params_pending_manual_verify(client, monkeypatch):
    """1.6 集成：LLM 与规则冲突的参数落库为两条候选并标 conflict（不覆盖、待人工核验）。"""
    monkeypatch.setattr(llm, "llm_configured", lambda: True)
    monkeypatch.setattr(llm, "llm_extract", lambda text: {
        "product": {"name": "冲突测试扇", "brand": "美的"},
        "params": [{
            "category": "技术参数", "key": "功率", "value": "45", "unit": "W",
            "raw_unit": "W", "source": "模型提取", "evidence_quote": "LLM 认为 45W",
            "test_conditions": "", "extract_method": "llm",
        }],
    })
    r = client.post("/api/collect", json={"input_type": "text", "value": "冲突测试扇\n额定功率50W\n"})
    assert r.status_code == 201
    job = client.get(f"/api/jobs/{r.json()['id']}").json()
    assert job["status"] == "success", job["log"]
    detail = client.get(f"/api/products/{job['product_id']}").json()
    powers = [p for p in detail["params"] if p["key"] == "功率"]
    assert len(powers) == 2
    assert {p["value"] for p in powers} == {"45", "50"}
    assert all(p["conflict_flag"] and p["verify_status"] == "conflict" and p["verified"] is False for p in powers)
    assert all(p["conflict_detail"] for p in powers)
    assert all(p["source"] and p["evidence_quote"] for p in powers)
