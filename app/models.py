# -*- coding: utf-8 -*-
"""商品知识库数据模型。"""
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from .db import Base


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True)
    name = Column(String(256), nullable=False, default="未命名商品")
    brand = Column(String(128), default="")
    model = Column(String(128), default="")
    category = Column(String(64), default="电风扇")
    price = Column(String(64), default="")
    release_date = Column(String(64), default="")
    # draft 草稿 / pending_review 待审核 / verified 已入库 / rejected 已驳回
    status = Column(String(32), default="draft", index=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    params = relationship("ProductParam", back_populates="product", cascade="all, delete-orphan")
    evidence = relationship("ProductEvidence", back_populates="product", cascade="all, delete-orphan")
    audits = relationship("AuditLog", back_populates="product", cascade="all, delete-orphan")


class ProductParam(Base):
    """单条参数：必须带数据来源；测试条件原文没有就留空，不编造。"""
    __tablename__ = "product_params"

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), index=True, nullable=False)
    category = Column(String(64), nullable=False)      # 六类之一
    key = Column(String(128), nullable=False)          # 参数名（如 功率）
    value = Column(Text, default="")                   # 参数值
    unit = Column(String(32), default="")              # 单位
    source = Column(Text, default="")                  # 数据来源（原文依据 / 出处）
    source_url = Column(String(1024), default="")
    test_conditions = Column(Text, default="")         # 测试条件（原文未标注则留空）
    verified = Column(Boolean, default=False)          # 人工核对标记
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    product = relationship("Product", back_populates="params")


class ProductEvidence(Base):
    __tablename__ = "product_evidence"

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), index=True, nullable=False)
    type = Column(String(64), default="其他")
    title = Column(String(256), default="")
    url = Column(String(1024), default="")
    note = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow)

    product = relationship("Product", back_populates="evidence")


class CollectionJob(Base):
    """采集 Agent 任务。"""
    __tablename__ = "collection_jobs"

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    input_type = Column(String(32), nullable=False)    # url / text / pdf / excel / image
    input_value = Column(Text, default="")             # 完整输入（URL / 全文 / 文件路径）
    input_summary = Column(String(512), default="")    # 展示用摘要
    status = Column(String(32), default="pending")     # pending / running / success / failed
    log = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime, nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), index=True, nullable=False)
    action = Column(String(64), nullable=False)        # submit / approve / reject / reset
    detail = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow)

    product = relationship("Product", back_populates="audits")
