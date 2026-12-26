# -*- coding: utf-8 -*-
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# 测试环境：独立 sqlite 库 + 禁用真实 LLM（默认走规则，LLM 用例单独 monkeypatch）
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_geo.db")
os.environ.pop("LLM_API_KEY", None)
os.environ["UPLOADS_DIR"] = os.path.join(tempfile.gettempdir(), "geo_test_uploads")
os.makedirs(os.environ["UPLOADS_DIR"], exist_ok=True)

import pytest
from fastapi.testclient import TestClient

from app import main as main_mod
from app.db import Base, engine
from app import models  # noqa: F401


@pytest.fixture(scope="session")
def client():
    try:
        if os.path.exists("test_geo.db"):
            os.remove("test_geo.db")
    except Exception:
        pass
    with TestClient(main_mod.app) as c:
        yield c


@pytest.fixture(autouse=True)
def clean_db(client):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


# ---------------------------------------------------------------- helpers

def create_product(client, name="测试风扇", brand="美的", model="AB12", price="199", release_date=""):
    r = client.post("/api/products", json={
        "name": name, "brand": brand, "model": model, "category": "电风扇",
        "price": price, "release_date": release_date,
    })
    assert r.status_code == 201, r.text
    return r.json()


def add_param(client, pid, category, key, value, unit="", test_conditions="", source="官网参数页",
              evidence_quote="原文证据", verify=False, raw_unit=""):
    r = client.post(f"/api/products/{pid}/params", json={
        "category": category, "key": key, "value": value, "unit": unit,
        "raw_unit": raw_unit or unit, "source": source, "source_url": "",
        "test_conditions": test_conditions, "evidence_quote": evidence_quote,
    })
    assert r.status_code == 201, r.text
    prm = r.json()
    if verify:
        r2 = client.patch(f"/api/params/{prm['id']}", json={"verified": True})
        assert r2.status_code == 200, r2.text
        prm = r2.json()
    return prm


def make_verified_product(client, name="美的AB12风扇", brand="美的", model="AB12", price="199"):
    """创建含已核验事实的商品：品牌/型号/售价199 + 功率15W + 一档噪声26.6dB + 高档噪声55dB。"""
    p = create_product(client, name=name, brand=brand, model=model, price=price)
    pid = p["id"]
    # 商品创建时已自动同步 基础信息（名称/品牌/型号/售价），逐个核验
    for prm in client.get(f"/api/products/{pid}").json()["params"]:
        client.patch(f"/api/params/{prm['id']}", json={"verified": True})
    add_param(client, pid, "技术参数", "功率", "15", "W", evidence_quote="额定功率15W", verify=True)
    add_param(client, pid, "技术参数", "噪声", "26.6", "dB", test_conditions="1档",
              evidence_quote="1档噪声26.6dB", verify=True)
    add_param(client, pid, "技术参数", "噪声", "55", "dB", test_conditions="高档",
              evidence_quote="高档噪声55dB", verify=True)
    return client.get(f"/api/products/{pid}").json()
