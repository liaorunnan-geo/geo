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
    questions = relationship("UserQuestion", back_populates="product", cascade="all, delete-orphan")
    articles = relationship("ContentArticle", back_populates="product", cascade="all, delete-orphan")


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


class UserQuestion(Base):
    """用户问题库（模块二）：消费者会问 AI 的问题。"""
    __tablename__ = "user_questions"

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), index=True, nullable=False)
    intent = Column(String(32), nullable=False, default="选购")        # 价格/静音/节能/场景/对比/选购/功能
    question = Column(Text, nullable=False)                             # 消费者问题
    advantage = Column(Text, default="")                                # 对应本品优势/参数（知识库事实）
    rationale = Column(Text, default="")                                # 为什么消费者会问
    priority = Column(Integer, default=60)                              # 0-100 热度×匹配度
    is_key = Column(Boolean, default=False)                             # 是否重点问题（5~10 个）
    source = Column(String(16), default="llm")                          # llm / rule / manual
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    product = relationship("Product", back_populates="questions")


class AiAnalysisRun(Base):
    """AI 推荐分析（模块三）：某问题在某 AI 引擎（开联网搜索）的回答 + LLM 结构化解析。"""
    __tablename__ = "ai_analysis_runs"

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True, index=True)
    question_text = Column(Text, nullable=False)
    engine = Column(String(32), nullable=False)            # 豆包 / DeepSeek / Kimi / 其他
    search_enabled = Column(Boolean, default=True)         # 是否开启联网搜索
    answer_text = Column(Text, default="")                 # AI 回答全文（证据原文）
    recommendations_json = Column(Text, default="[]")      # [{rank, brand, model, price_hint, key_params, reason}]
    why_json = Column(Text, default="[]")                  # 推荐原因/选购标准 [str]
    citations_json = Column(Text, default="[]")            # [{site, title, url, note}]
    evidence_json = Column(Text, default="[]")             # [{param, detail}] 引文提供的参数/证据
    brands_json = Column(Text, default="[]")               # 推荐品牌列表
    our_mentioned = Column(Boolean, default=False)         # 是否提到我方产品
    our_comment = Column(Text, default="")
    missing_info_json = Column(Text, default="[]")         # 我方缺少的公开信息 [str]
    analysis_json = Column(Text, default="{}")             # 完整解析 JSON
    source = Column(String(16), default="browser")         # 录入来源
    created_at = Column(DateTime, default=utcnow)


class ContentArticle(Base):
    """内容生产（模块四）：按人群匹配平台，基于商品知识库 + 用户问题生成平台风格文章。"""
    __tablename__ = "content_articles"

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), index=True, nullable=False)
    persona = Column(String(64), default="general")          # 人群 key 或 custom
    persona_label = Column(String(128), default="")          # 人群展示名
    platform = Column(String(64), default="xiaohongshu")     # 平台 key
    platform_label = Column(String(64), default="")          # 平台展示名
    title = Column(String(300), default="")
    body = Column(Text, default="")                          # 平台风格正文
    tags_json = Column(Text, default="[]")                   # 话题标签 / 关键词 [str]
    summary = Column(Text, default="")                       # 摘要 / 导语 / 封面文案
    meta_json = Column(Text, default="{}")                   # 选项、平台匹配理由、覆盖问题、事实核对、提醒
    word_count = Column(Integer, default=0)
    source = Column(String(16), default="llm")               # llm / rule
    status = Column(String(32), default="draft")             # draft 草稿 / approved 已审
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    product = relationship("Product", back_populates="articles")
    reviews = relationship("ContentReview", back_populates="article", cascade="all, delete-orphan")
    publications = relationship("ContentPublication", back_populates="article", cascade="all, delete-orphan")


class ContentReview(Base):
    """人工审核记录（模块四升级）：每篇文章的提交/通过/驳回/重新提交全部留痕。"""
    __tablename__ = "content_reviews"

    id = Column(Integer, primary_key=True)
    article_id = Column(Integer, ForeignKey("content_articles.id", ondelete="CASCADE"), index=True, nullable=False)
    action = Column(String(32), nullable=False)            # submit / approve / reject / resubmit
    reviewer = Column(String(64), default="人工审核员")
    note = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow)

    article = relationship("ContentArticle", back_populates="reviews")


class ContentPublication(Base):
    """发布任务（模块六）：审核通过的文章 → 发布主Agent 预检/组包/选平台技能 → 浏览器发布子Agent 执行 → 回填结果。"""
    __tablename__ = "content_publications"

    id = Column(Integer, primary_key=True)
    article_id = Column(Integer, ForeignKey("content_articles.id", ondelete="CASCADE"), index=True, nullable=False)
    platform = Column(String(64), nullable=False)           # 目标平台 key
    platform_label = Column(String(64), default="")
    account = Column(String(128), default="")               # 目标账号/备注
    # queued 待发布 / processing 发布中 / published 已发布 / draft_saved 已存草稿 / failed 失败 / canceled 已取消
    status = Column(String(32), default="queued", index=True)
    skill_id = Column(String(64), default="")               # 选中的浏览器发布技能
    skill_name = Column(String(128), default="")
    preflight_json = Column(Text, default="{}")             # 预检结果 {checks, passed, ...}
    plan_json = Column(Text, default="[]")                  # 浏览器操作计划（给浏览器发布子Agent）
    meta_json = Column(Text, default="{}")                  # 发布包、编排记录、结果回填信息
    url = Column(String(1024), default="")                  # 发布后的作品链接
    post_id = Column(String(128), default="")               # 平台作品 ID
    result_note = Column(Text, default="")
    evidence_json = Column(Text, default="[]")              # 发布证据 [{type, value}]
    worker = Column(String(128), default="")                # 执行者（浏览器发布子Agent标识）
    claimed_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    article = relationship("ContentArticle", back_populates="publications")
