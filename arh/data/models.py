"""
数据模型定义

使用 SQLAlchemy ORM 定义数据表结构。
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import Column, String, Integer, Float, Text, DateTime, Boolean, JSON
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """SQLAlchemy 声明式基类"""
    pass


class Paper(Base):
    """论文数据模型"""
    __tablename__ = "papers"

    uid = Column(String(32), primary_key=True)  # URL 哈希
    title = Column(String(500), nullable=False, index=True)
    url = Column(String(500), nullable=False)
    abstract = Column(Text, default="")
    authors = Column(JSON, default=list)  # 作者列表
    keywords = Column(JSON, default=list)  # 关键词列表
    source = Column(String(50), default="arxiv")  # 来源平台
    category = Column(String(100), default="")  # 一级分类
    sub_category = Column(String(100), default="")  # 二级分类（AI细分领域）
    published_at = Column(DateTime, nullable=True)
    crawled_at = Column(DateTime, default=datetime.utcnow)
    summary = Column(Text, default="")  # LLM 生成摘要
    custom_tags = Column(JSON, default=list)  # 用户自定义标签
    is_favorited = Column(Boolean, default=False)  # 是否收藏
    notes = Column(Text, default="")  # 用户笔记
    extra_info = Column(JSON, default=dict)  # 额外元信息

    # 学术富化字段（Phase 0 新增，全部 nullable 向后兼容）
    doi = Column(String(100), nullable=True, index=True)  # DOI 标识符
    citation_count = Column(Integer, default=0)  # 引用数（S2）
    reference_count = Column(Integer, default=0)  # 参考文献数（S2/Crossref）
    oa_status = Column(String(20), default="")  # open/closed/green/gold/bronze/hybrid
    venue = Column(String(200), default="")  # 发表会议/期刊
    venue_ranking = Column(String(20), default="")  # CCF-A/B/C, CORE A*/A/B/C
    tldr = Column(Text, default="")  # S2 AI 生成的一句话摘要
    s2_id = Column(String(50), nullable=True, index=True)  # Semantic Scholar paper ID
    openalex_id = Column(String(50), nullable=True, index=True)  # OpenAlex work ID
    oa_pdf_url = Column(String(500), default="")  # Unpaywall OA PDF URL
    fields_of_study = Column(JSON, default=list)  # S2/OpenAlex 领域分类


class ConferenceDeadline(Base):
    """会议截止日期模型"""
    __tablename__ = "conference_deadlines"

    uid = Column(String(32), primary_key=True)  # conference+year+track 哈希
    conference = Column(String(100), nullable=False, index=True)  # e.g., "NeurIPS"
    year = Column(Integer, nullable=False)
    ccf_rank = Column(String(10), default="")  # A/B/C
    core_rank = Column(String(10), default="")  # A*/A/B/C
    track = Column(String(100), default="")  # e.g., "Research Track"
    deadline = Column(DateTime, nullable=True)  # 投稿截止日期
    timezone = Column(String(50), default="UTC")  # 截止日期时区
    url = Column(String(500), default="")  # 会议 URL
    categories = Column(JSON, default=list)  # 学科领域
    crawled_at = Column(DateTime, default=datetime.utcnow)


class Model(Base):
    """开源模型数据模型"""
    __tablename__ = "models"

    uid = Column(String(32), primary_key=True)
    name = Column(String(200), nullable=False, index=True)
    url = Column(String(500), nullable=False)
    description = Column(Text, default="")
    downloads = Column(Integer, default=0)
    likes = Column(Integer, default=0)
    tags = Column(JSON, default=list)
    source = Column(String(50), default="huggingface")
    sub_category = Column(String(100), default="")
    updated_at = Column(DateTime, nullable=True)
    crawled_at = Column(DateTime, default=datetime.utcnow)
    summary = Column(Text, default="")
    custom_tags = Column(JSON, default=list)
    extra_info = Column(JSON, default=dict)


class Project(Base):
    """开源项目数据模型"""
    __tablename__ = "projects"

    uid = Column(String(32), primary_key=True)
    name = Column(String(200), nullable=False, index=True)
    url = Column(String(500), nullable=False)
    description = Column(Text, default="")
    stars = Column(Integer, default=0)
    forks = Column(Integer, default=0)
    language = Column(String(50), default="")
    tags = Column(JSON, default=list)
    source = Column(String(50), default="github")
    sub_category = Column(String(100), default="")
    updated_at = Column(DateTime, nullable=True)
    crawled_at = Column(DateTime, default=datetime.utcnow)
    summary = Column(Text, default="")
    custom_tags = Column(JSON, default=list)
    extra_info = Column(JSON, default=dict)


class UserConfig(Base):
    """用户配置模型"""
    __tablename__ = "user_configs"

    user_id = Column(String(100), primary_key=True)
    keywords = Column(JSON, default=list)  # 关注关键词
    focus_areas = Column(JSON, default=list)  # 关注领域
    push_frequency = Column(String(20), default="daily")  # 推送频率
    push_channels = Column(JSON, default=list)  # 推送通道
    llm_provider = Column(String(50), default="openai")  # LLM 提供商
    llm_model = Column(String(100), default="")  # LLM 模型
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class InteractionRecord(Base):
    """交互记录模型"""
    __tablename__ = "interaction_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(100), index=True)
    channel = Column(String(50))  # 来源通道
    query = Column(Text)  # 用户输入
    response = Column(Text)  # 系统回复
    intent = Column(String(100), default="")  # 识别的意图
    created_at = Column(DateTime, default=datetime.utcnow)


class Conversation(Base):
    """对话模型 — 多对话管理"""
    __tablename__ = "conversations"

    id = Column(String(36), primary_key=True)  # UUID
    user_id = Column(String(200), index=True)  # unified_msg_origin
    platform_id = Column(String(50), default="")  # 来源平台
    title = Column(String(200), default="")
    persona_id = Column(String(50), default="default")
    history = Column(JSON, default=list)  # [{role, content}, ...]
    token_usage = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Persona(Base):
    """人格模型"""
    __tablename__ = "personas"

    id = Column(String(50), primary_key=True)
    name = Column(String(100), nullable=False)
    system_prompt = Column(Text, nullable=False)
    description = Column(Text, default="")
    is_default = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)
