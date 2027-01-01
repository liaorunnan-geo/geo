# -*- coding: utf-8 -*-
"""文章生成提示词 v2 回归测试：借鉴开源 GEO 项目的答案前置/可抽取块/自包含句/平台适配，同时保留事实红线。"""
import json
from types import SimpleNamespace

from app import templates
from app.agent import content_writer
from conftest import make_verified_product


def _prod():
    return SimpleNamespace(
        id=1, name="美的AB12风扇", brand="美的", model="AB12", category="电风扇",
        price="199", release_date="",
        params=[SimpleNamespace(
            id=1, category="技术参数", key="功率", value="15", unit="W",
            test_conditions="", verified=True, verify_status="verified",
            source="官网参数页", source_url="", evidence_quote="额定功率15W",
        )],
        evidence=[],
    )


def _qs():
    return [SimpleNamespace(id=1, question="卧室晚上安静的风扇怎么选？", intent="静音", priority=90, is_key=True)]


def test_prompt_v2_geo_rules_and_red_lines_present_for_all_platforms():
    """v2 核心条款齐全；7 个平台占位符全部替换；红线/策略上下文占位保留。"""
    prod, qs = _prod(), _qs()
    must = [
        "GEO 写作效果规范", "答案前置", "可独立摘走", "带单位的数字",
        "本次意图词维度", "五维写作要求",
        "编号步骤", "FAQ", "短段落", "自包含句", "少用「它 / 这款 / 该机」",
        "适合谁 / 不适合谁", "官方参数未标注", "反关键词堆砌", "反模板腔", "禁止自创标准与最高级", "品牌 + 型号",
        "长文平台：知乎 / 什么值得买 / 微信公众号",
        # 原有红线必须保留
        "严禁编造", "禁止虚构亲身经历", "不得写入任何 URL", "严格输出 JSON",
    ]
    for key, pl in templates.PLATFORM_MAP.items():
        prompt = content_writer.build_write_prompt(
            prod, "人群：参数党（25-40 岁）", pl, qs, extra="补充：不要夸大", strategy={},
        )
        assert "__" not in prompt, f"{key} 仍有未替换占位符"
        assert pl["structure"] in prompt and pl["length"] in prompt and pl["title_rule"] in prompt
        for w in must:
            assert w in prompt, f"{key} 缺少提示词条款：{w}"
        assert "本次额外要求" in prompt and "补充：不要夸大" in prompt


def test_prompt_v2_includes_strategy_and_verified_facts_only():
    """策略上下文只作选题；知识库只注入已核验参数；未核验参数不进 Prompt。"""
    prod = _prod()
    prod.params.append(SimpleNamespace(
        id=2, category="技术参数", key="风量", value="99", unit="m³/min",
        test_conditions="", verified=False, verify_status="pending",
        source="官网", source_url="", evidence_quote="",
    ))
    strategy = {
        "competitors": [{"name": "美的CD34", "brand": "美的", "model": "CD34", "count": 3, "reasons": ["价格低"]}],
        "missing_info": ["能效等级"],
        "topics": [{"topic": "静音对比", "reason": "缺口"}],
    }
    prompt = content_writer.build_write_prompt(prod, "人群：参数党", templates.PLATFORM_MAP["zhihu"],
                                               _qs(), strategy=strategy)
    assert "CD34" in prompt and "能效等级" in prompt and "静音对比" in prompt
    assert "- 功率：15 W" in prompt
    assert "99" not in prompt  # 未核验风量不得进入 Prompt


def test_article_meta_records_prompt_version_and_llm_prompt_is_v2(client, monkeypatch):
    """内容生成走 LLM 时：实际 Prompt 为 v2，文章 meta 记录 prompt_version。"""
    from app.agent import llm as llm_mod

    assert content_writer.WRITE_PROMPT_VERSION == "v2.3-20270102"
    p = make_verified_product(client, name="美的AB12提示词测试")
    pid = p["id"]
    client.post(f"/api/products/{pid}/questions", json={
        "intent": "静音", "question": "卧室晚上安静的风扇怎么选？", "is_key": True, "priority": 90,
    })
    captured = {}

    def fake_chat(messages, max_tokens=2500, temperature=0.1):
        captured["prompt"] = "\n".join(m["content"] for m in messages if isinstance(m.get("content"), str))
        return json.dumps({
            "title": "美的AB12风扇：199元卧室静音参数解读",
            "summary": "美的AB12风扇额定功率15W，一档噪声26.6dB，售价199元。",
            "body": "美的AB12风扇是一台售价 199 元的电风扇，额定功率 15 W。一档噪声 26.6 dB（1 米距离），高档噪声 55 dB。适合卧室夜间使用。",
            "tags": ["电风扇", "美的AB12"],
            "cover_text": "美的AB12参数速览",
            "covered_questions": ["卧室晚上安静的风扇怎么选？"],
            "facts_used": [{"key": "功率", "value": "15 W"}],
            "self_check": "仅使用已核验参数",
        }, ensure_ascii=False)

    monkeypatch.setattr(llm_mod, "llm_configured", lambda: True)
    monkeypatch.setattr(llm_mod, "_post_chat", fake_chat)

    r = client.post(f"/api/products/{pid}/content/generate", json={"persona": "value_buyer", "platform": "zhihu"})
    assert r.status_code == 201, r.text
    job = client.get(f"/api/jobs/{r.json()['job_id']}").json()
    assert job["status"] == "success", job["log"]
    arts = client.get(f"/api/content/articles?product_id={pid}").json()
    assert len(arts) == 1
    a = arts[0]
    assert a["status"] == "pending_review"
    assert a["meta"]["prompt_version"] == "v2.3-20270102"
    prompt = captured["prompt"]
    assert "GEO 写作效果规范" in prompt and "答案前置" in prompt and "可独立摘走" in prompt
    assert "已核验商品知识库" in prompt and "严禁编造" in prompt
    assert "__" not in prompt
