# -*- coding: utf-8 -*-
"""请求体模型。"""
from typing import Optional

from pydantic import BaseModel


class ProductCreate(BaseModel):
    name: str = ""
    brand: str = ""
    model: str = ""
    category: str = "电风扇"
    price: str = ""
    release_date: str = ""


class ProductUpdate(BaseModel):
    name: Optional[str] = None
    brand: Optional[str] = None
    model: Optional[str] = None
    category: Optional[str] = None
    price: Optional[str] = None
    release_date: Optional[str] = None


class ParamCreate(BaseModel):
    category: str
    key: str
    value: str = ""
    unit: str = ""
    source: str = ""
    source_url: str = ""
    test_conditions: str = ""


class ParamUpdate(BaseModel):
    category: Optional[str] = None
    key: Optional[str] = None
    value: Optional[str] = None
    unit: Optional[str] = None
    source: Optional[str] = None
    source_url: Optional[str] = None
    test_conditions: Optional[str] = None
    verified: Optional[bool] = None


class EvidenceCreate(BaseModel):
    type: str = "其他"
    title: str = ""
    url: str = ""
    note: str = ""


class CollectRequest(BaseModel):
    input_type: str  # url | text
    value: str
    product_id: Optional[int] = None


class AuditRequest(BaseModel):
    action: str  # submit | approve | reject | reset
    detail: str = ""
