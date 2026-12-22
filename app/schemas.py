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


class QuestionCreate(BaseModel):
    intent: str = "选购"
    question: str
    advantage: str = ""
    rationale: str = ""
    priority: int = 60
    is_key: bool = False


class QuestionUpdate(BaseModel):
    intent: Optional[str] = None
    question: Optional[str] = None
    advantage: Optional[str] = None
    rationale: Optional[str] = None
    priority: Optional[int] = None
    is_key: Optional[bool] = None


class AiRunCreate(BaseModel):
    engine: str
    question: str
    answer: str
    citations: str = ""          # 每行一条：站点|标题|链接|备注（后两项可省）
    product_id: Optional[int] = None


class ContentGenerateRequest(BaseModel):
    persona: str = "general"
    platform: str = ""           # 留空则由 Agent 按人群自动匹配
    question_ids: Optional[list[int]] = None
    extra: str = ""
    custom_persona: str = ""


class ContentUpdate(BaseModel):
    title: Optional[str] = None
    body: Optional[str] = None
    tags: Optional[list[str]] = None
    summary: Optional[str] = None
    status: Optional[str] = None


class ContentReviewRequest(BaseModel):
    action: str                 # approve 通过 / reject 驳回 / resubmit 重新提交审核
    reviewer: str = ""
    note: str = ""


class PublishCreate(BaseModel):
    platform: str = ""          # 留空默认文章原平台
    account: str = ""


class PublishClaim(BaseModel):
    worker: str = ""


class PublishResult(BaseModel):
    status: str                 # published 已发布 / draft_saved 已存草稿 / failed 失败
    url: str = ""
    post_id: str = ""
    note: str = ""
    worker: str = ""
    evidence: Optional[list] = None
