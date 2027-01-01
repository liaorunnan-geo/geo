# -*- coding: utf-8 -*-
"""v0.8 自动采样 worker（豆包优先）回归测试：矩阵/载荷/落库/模拟浏览器。"""
import json
from pathlib import Path

from app.agent import ai_sampler


class _Resp:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._data


class _FakeClient:
    def __init__(self, questions):
        self.questions = questions
        self.posted = []
        self.closed = False

    def get(self, path):
        assert path == "/api/products/1/questions"
        return _Resp({"questions": self.questions})

    def post(self, path, json=None):
        assert path == "/api/ai-analysis/runs"
        self.posted.append(json)
        return _Resp({"id": len(self.posted)})

    def close(self):
        self.closed = True


class _FakeBrowser:
    def __init__(self):
        self.opened = []
        self.closed = False
        self.shots = []

    def open(self, url):
        self.opened.append(url)

    def eval_js(self, js):
        if "const inputSels" in js:
            return {"ok": True}
        if "const sendTexts" in js:
            return {"clicked": True, "text": "发送"}
        if "const sels" in js:
            return {"found": True, "text": "首选推荐 美的AB12，售价199元。",
                    "citations": [{"url": "https://zhuanlan.zhihu.com/p/1", "title": "我们的评测"}],
                    "generating": False, "login_hint": False, "fallback": False}
        return {"clicked": False}

    def press(self, key):
        return None

    def screenshot(self, path):
        Path(path).write_bytes(b"png")
        self.shots.append(path)

    def close(self):
        self.closed = True


def test_build_matrix_order_and_repeats():
    qs = [{"id": 11, "question": "Q1"}, {"id": 12, "question": "Q2"}]
    m = ai_sampler.build_matrix(qs, ["doubao", "deepseek"], 2)
    assert len(m) == 8
    assert [x["engine"] for x in m[:4]] == ["doubao"] * 4
    assert [(x["question_id"], x["sample_index"]) for x in m[:4]] == [(11, 1), (11, 2), (12, 1), (12, 2)]
    assert all(x["engine_name"] == "豆包" for x in m[:4])
    assert m[4]["engine"] == "deepseek"
    assert ai_sampler.DEFAULT_ENGINES[0] == "doubao"


def test_format_citations_and_payload():
    s = ai_sampler.format_citations([
        {"url": "https://zhuanlan.zhihu.com/p/1", "title": "我们的评测"},
        {"url": "https://zhuanlan.zhihu.com/p/1", "title": "dup"},
    ])
    assert s == "zhuanlan.zhihu.com|我们的评测|https://zhuanlan.zhihu.com/p/1|sampler"
    payload = ai_sampler.make_run_payload(1, {"id": 11, "question": "Q1"}, "doubao", 2, "answer",
                                         [{"url": "https://a.com/x", "title": "t"}],
                                         phase="post", test_batch="tb", search_enabled=True)
    assert payload["engine"] == "豆包" and payload["source"] == "sampler"
    assert payload["sample_index"] == 2 and payload["phase"] == "post" and payload["test_batch"] == "tb"
    assert payload["product_id"] == 1 and payload["question_id"] == 11


def test_run_sampler_with_fake_browser_posts_runs(tmp_path):
    qs = [{"id": 11, "question": "Q1", "is_key": True}, {"id": 12, "question": "Q2", "is_key": True}]
    client = _FakeClient(qs)
    summary = ai_sampler.run_sampler(
        product_id=1, engines=["doubao"], repeats=2, phase="baseline", base_url="http://test",
        key_only=True, test_batch="tb-test", headed=True, output_dir=str(tmp_path),
        interactive=False, browser_factory=lambda: _FakeBrowser(), client=client,
        sleep_fn=lambda s: None, log=lambda *a: None, timeout=3, interval=0.001, gap=0)
    assert summary["total"] == 4 and summary["success"] == 4 and summary["failed"] == 0, summary
    assert len(client.posted) == 4
    assert [p["sample_index"] for p in client.posted] == [1, 2, 1, 2]
    assert all(p["source"] == "sampler" for p in client.posted)
    assert all(p["engine"] == "豆包" for p in client.posted)
    assert all(p["test_batch"] == "tb-test" for p in client.posted)
    assert "zhuanlan.zhihu.com|我们的评测|https://zhuanlan.zhihu.com/p/1|sampler" == client.posted[0]["citations"]
    assert (tmp_path / "summary.json").exists()
    assert json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))["success"] == 4
    assert len(list(tmp_path.glob("*.png"))) == 4


def test_ai_run_api_accepts_sampler_source(client):
    r = client.post("/api/ai-analysis/runs", json={
        "engine": "豆包", "question": "Q1", "answer": "首选推荐美的AB12，额定功率15W。",
        "citations": "zhihu|t|https://zhuanlan.zhihu.com/p/1|note", "phase": "baseline",
        "source": "sampler", "sample_index": 3, "test_batch": "tb-api", "search_enabled": True,
    })
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["source"] == "sampler" and d["sample_index"] == 3 and d["test_batch"] == "tb-api"
