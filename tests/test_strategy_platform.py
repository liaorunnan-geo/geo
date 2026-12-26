# -*- coding: utf-8 -*-
"""六、内容策略打通 AI 推荐分析 + 资料补充任务；七、平台推荐算法信号与停用渠道处理。"""
import json
from types import SimpleNamespace

from app.db import SessionLocal
from app.models import Product
from app.agent import content_writer, geo_strategy, llm as llm_mod
from app import templates
from conftest import add_param, make_verified_product


def _fake_analysis(competitor=True):
    return json.dumps({
        "recommendations": [
            {"rank": 1, "brand": "美的", "model": "CD34", "price_hint": "259元",
             "key_params": "7档风速、低噪", "reason": "档位多、价格低、品牌售后好"},
            {"rank": 2, "brand": "格力", "model": "FD-4012", "price_hint": "289元",
             "key_params": "大风量", "reason": "风量大"},
        ] if competitor else [],
        "why": ["档位多适合精细调节", "低噪适合卧室", "品牌售后有保障"],
        "citations": [
            {"site": "知乎", "title": "200元档风扇怎么选", "url": "https://www.zhihu.com/question/123/answer/1",
             "note": "给出竞品档位与价格对比"},
        ],
        "evidence": [{"param": "档位", "detail": "竞品 7 档调速"}],
        "our_mentioned": False,
        "our_comment": "未提及",
        "missing_info": ["能效等级", "实测噪声", "第三方测评文章"],
    }, ensure_ascii=False)


def _add_ai_run(client, pid, monkeypatch, question="卧室200元以内电风扇推荐？", answer="推荐美的CD34。"):
    with monkeypatch.context() as m:
        m.setattr(llm_mod, "llm_configured", lambda: True)
        m.setattr(llm_mod, "_post_chat", lambda *a, **k: _fake_analysis())
        r = client.post("/api/ai-analysis/runs", json={
            "engine": "豆包", "question": question, "answer": answer,
            "citations": "知乎|200元档风扇怎么选|https://www.zhihu.com/question/123/answer/1|",
            "product_id": pid,
        })
    assert r.status_code == 201, r.text
    return r.json()


def test_content_strategy_bridges_ai_analysis_and_gap_tasks(client, monkeypatch):
    p = make_verified_product(client, name="美的AB12风扇")
    pid = p["id"]
    run = _add_ai_run(client, pid, monkeypatch)
    assert "能效等级" in run["missing_info"]

    # 资料补充任务已从 AI missing_info 生成
    gaps = client.get(f"/api/products/{pid}/gap-tasks").json()
    titles = [t["title"] for t in gaps["tasks"]]
    assert "能效等级" in titles and "实测噪声" in titles
    t = gaps["tasks"][0]
    upd = client.patch(f"/api/gap-tasks/{t['id']}", json={"status": "in_progress"}).json()
    assert upd["status"] == "in_progress"

    # 内容策略接口：竞品 / 原因 / 引用 / 缺口 / 历史效果 / 选题 / 渠道
    st = client.get(f"/api/products/{pid}/content-strategy").json()
    comp_names = [c["name"] for c in st["competitors"]]
    assert any("CD34" in n for n in comp_names)
    assert any("档位多" in r for r in st["competitor_reasons"])
    assert any("zhihu.com" in (c.get("url") or "") for c in st["citations"])
    assert "能效等级" in st["missing_info"]
    assert st["topics"] and any(tp.get("evidence_required") for tp in st["topics"])
    assert st["channel_strategy"]["recommendations"]
    assert "history_effect" in st

    # 内容生成（规则兜底）meta 写入 content_strategy，且文章仅用已核验事实
    client.post(f"/api/products/{pid}/questions", json={
        "intent": "静音", "question": "卧室晚上安静的风扇怎么选？", "is_key": True, "priority": 90,
    })
    g = client.post(f"/api/products/{pid}/content/generate", json={"persona": "value_buyer", "platform": "zhihu"})
    assert g.status_code == 201, g.text
    job = client.get(f"/api/jobs/{g.json()['job_id']}").json()
    assert job["status"] == "success", job["log"]
    art = client.get(f"/api/content/articles?product_id={pid}").json()[0]
    cs = art["meta"]["content_strategy"]
    assert any("CD34" in c["name"] for c in cs["competitors"])
    assert "能效等级" in cs["missing_info"]
    assert cs["topics"]
    assert art["meta"]["fact_check_passed"] is True


def test_llm_writing_prompt_injects_strategy_but_forbids_fabrication(client, monkeypatch):
    p = make_verified_product(client, name="美的AB12风扇")
    pid = p["id"]
    _add_ai_run(client, pid, monkeypatch)
    strategy = client.get(f"/api/products/{pid}/content-strategy").json()
    brief = content_writer.format_strategy_brief(strategy)
    assert "CD34" in brief
    assert "能效等级" in brief
    assert "禁止编造" in brief or "不得" in brief

    captured = {}

    def fake_chat(messages, max_tokens=2500, temperature=0.1):
        captured["prompt"] = "\n".join(m["content"] for m in messages if isinstance(m.get("content"), str))
        return json.dumps({
            "title": "美的AB12风扇：已核验参数解读",
            "summary": "美的AB12已核验参数解读",
            "body": "美的AB12额定功率15W，售价199元，一档噪声26.6dB。参数以官方已核验信息为准。",
            "tags": ["电风扇", "美的AB12"],
            "cover_text": "美的AB12参数快照",
            "covered_questions": ["卧室晚上安静的风扇怎么选？"],
            "facts_used": [{"key": "功率", "value": "15 W"}],
            "self_check": "仅使用已核验参数",
        }, ensure_ascii=False)

    monkeypatch.setattr(llm_mod, "_post_chat", fake_chat)
    with SessionLocal() as s:
        product = s.get(Product, pid)
        platform = templates.PLATFORM_MAP["zhihu"]
        qs = [SimpleNamespace(id=1, question="卧室晚上安静的风扇怎么选？", advantage="", intent="静音")]
        raw = content_writer.llm_write(product, "人群：参数党", platform, qs, strategy=strategy)
        check = content_writer.validate_article(product, raw, qs)
    prompt = captured["prompt"]
    assert "CD34" in prompt                      # 竞品信息进入 Prompt（选题参考）
    assert "能效等级" in prompt                  # 公开信息缺口进入 Prompt
    assert "已核验商品知识库" in prompt
    assert "严禁编造" in prompt or "不得" in prompt
    assert check["passed"] is True, check["errors"]


def test_platform_recommendation_signals_and_disabled_channel(client, monkeypatch):
    # 冷启动：value_buyer 原规则首选 smzdm；停用渠道 xiaohongshu 绝不能成为自动首选
    cold = client.get("/api/content/recommend?persona=value_buyer").json()
    assert cold["signals_applied"] is False
    assert cold["top"]["key"] == "smzdm"
    assert cold["recommendations"][0]["score"] == cold["recommendations"][1]["score"] + 8
    assert cold["algorithm"].startswith("v0.7")
    xhs = [r for r in cold["recommendations"] if r["key"] == "xiaohongshu"][0]
    assert xhs["disabled"] is True and xhs["recommended"] is False

    # student 的第一顺位原本是小红书（已停用）→ 自动首选应顺延到下一个启用渠道（知乎）
    st = client.get("/api/content/recommend?persona=student").json()
    assert st["top"]["key"] == "zhihu"
    assert st["top"]["disabled"] is False

    # 历史信号：知乎被 AI 引用 5 次 → 超过 smzdm 成为首选
    p = make_verified_product(client, name="信号测试扇")
    pid = p["id"]
    with monkeypatch.context() as m:
        m.setattr(llm_mod, "llm_configured", lambda: True)
        m.setattr(llm_mod, "_post_chat", lambda *a, **k: json.dumps({
            "recommendations": [], "why": [], "evidence": [], "citations": [], "missing_info": [],
            "our_mentioned": False, "our_comment": "未提及",
        }, ensure_ascii=False))
        for _ in range(5):
            r = client.post("/api/ai-analysis/runs", json={
                "engine": "豆包", "question": "电风扇怎么选？", "answer": "可以参考知乎文章。",
                "citations": "知乎|选购指南|https://www.zhihu.com/question/1/answer/2|参考",
                "product_id": pid,
            })
            assert r.status_code == 201, r.text

    rec = client.get(f"/api/content/recommend?persona=value_buyer&product_id={pid}").json()
    assert rec["signals_applied"] is True
    assert rec["top"]["key"] == "zhihu"
    zh = [r for r in rec["recommendations"] if r["key"] == "zhihu"][0]
    assert zh["signals"]["ai_citations"] == 5
    assert "AI 引用来源 5 次" in zh["reason"]

    # 即使停用渠道有极高信号，也不得自动首选
    r2 = content_writer.recommend_platforms("student", signals={
        "xiaohongshu": {"ai_citations": 99, "history_cited": 99, "indexed": 99},
    })
    assert r2["top"]["key"] != "xiaohongshu"
    xhs2 = [r for r in r2["recommendations"] if r["key"] == "xiaohongshu"][0]
    assert xhs2["disabled"] is True and xhs2["recommended"] is False
    assert r2["recommendations"][-1]["key"] == "xiaohongshu"


def test_platform_signals_history_cited_and_index(client):
    p = make_verified_product(client, name="信号统计扇")
    pid = p["id"]
    # 收录监测记录 indexed/not_indexed
    m1 = client.post("/api/effect/monitor", json={
        "product_id": pid, "channel": "zhihu", "url": "https://zhuanlan.zhihu.com/p/1",
        "index_status": "indexed", "engine": "百度",
    })
    assert m1.status_code == 201, m1.text
    client.post("/api/effect/monitor", json={
        "product_id": pid, "channel": "smzdm", "url": "https://post.smzdm.com/p/2",
        "index_status": "not_indexed", "engine": "百度",
    })
    with SessionLocal() as s:
        sig = geo_strategy.platform_signals(s, pid)
    assert sig["zhihu"]["indexed"] == 1
    assert sig["smzdm"]["not_indexed"] == 1
