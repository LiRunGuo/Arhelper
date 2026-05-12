"""
数据仓库层

封装所有数据库操作，提供简洁的数据访问接口，
连接爬虫、处理器、推荐器等上层模块。
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select, func, and_, desc
from sqlalchemy.orm import Session

from arh.core.logger import get_logger
from arh.data.models import Paper, Model, Project, UserConfig, InteractionRecord

logger = get_logger(__name__)


class PaperRepository:
    """论文数据仓库"""

    def __init__(self, session: Session):
        self.session = session

    def get_by_uid(self, uid: str) -> Optional[Paper]:
        return self.session.execute(
            select(Paper).where(Paper.uid == uid)
        ).scalar_one_or_none()

    def search(
        self,
        query: str = "",
        field: str = "",
        limit: int = 10,
        offset: int = 0,
    ) -> List[Paper]:
        """搜索论文"""
        stmt = select(Paper)

        conditions = []
        if query:
            conditions.append(Paper.title.ilike(f"%{query}%") | Paper.abstract.ilike(f"%{query}%"))
        if field:
            conditions.append(Paper.sub_category == field)

        if conditions:
            stmt = stmt.where(and_(*conditions))

        stmt = stmt.order_by(desc(Paper.published_at)).limit(limit).offset(offset)
        return list(self.session.execute(stmt).scalars().all())

    def get_recent(self, days: int = 7, limit: int = 20) -> List[Paper]:
        """获取最近 N 天的论文"""
        from datetime import timedelta
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        stmt = (
            select(Paper)
            .where(Paper.published_at >= cutoff)
            .order_by(desc(Paper.published_at))
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())

    def get_by_category(self, sub_category: str, limit: int = 10) -> List[Paper]:
        """按细分领域获取论文"""
        stmt = (
            select(Paper)
            .where(Paper.sub_category == sub_category)
            .order_by(desc(Paper.published_at))
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())

    def get_favorites(self, user_id: str = "") -> List[Paper]:
        """获取收藏的论文"""
        stmt = select(Paper).where(Paper.is_favorited == True)
        return list(self.session.execute(stmt).scalars().all())

    def toggle_favorite(self, uid: str) -> bool:
        """切换收藏状态"""
        paper = self.get_by_uid(uid)
        if paper:
            paper.is_favorited = not paper.is_favorited
            self.session.commit()
            return paper.is_favorited
        return False

    def count(self, source: str = "") -> int:
        """统计论文数量"""
        stmt = select(func.count(Paper.uid))
        if source:
            stmt = stmt.where(Paper.source == source)
        return self.session.execute(stmt).scalar() or 0

    def save(self, paper: Paper) -> Paper:
        """保存论文（新增或更新）"""
        existing = self.get_by_uid(paper.uid)
        if existing:
            for key, value in paper.__dict__.items():
                if key != '_sa_instance_state' and key != 'uid':
                    setattr(existing, key, value)
            self.session.commit()
            return existing
        else:
            self.session.add(paper)
            self.session.commit()
            return paper

    # ---- 学术富化查询 (Phase 0) ----

    def get_by_doi(self, doi: str) -> Optional[Paper]:
        """按 DOI 查询论文"""
        return self.session.execute(
            select(Paper).where(Paper.doi == doi)
        ).scalar_one_or_none()

    def get_by_s2_id(self, s2_id: str) -> Optional[Paper]:
        """按 Semantic Scholar ID 查询论文"""
        return self.session.execute(
            select(Paper).where(Paper.s2_id == s2_id)
        ).scalar_one_or_none()

    def search_by_venue(self, venue: str, limit: int = 10) -> List[Paper]:
        """按发表会议/期刊搜索论文"""
        stmt = (
            select(Paper)
            .where(Paper.venue.ilike(f"%{venue}%"))
            .order_by(desc(Paper.published_at))
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())

    def search_by_oa_status(self, oa_status: str, limit: int = 10) -> List[Paper]:
        """按 OA 状态搜索论文"""
        stmt = (
            select(Paper)
            .where(Paper.oa_status == oa_status)
            .order_by(desc(Paper.published_at))
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())

    def enrich_paper(self, uid: str, enrichment_data: Dict[str, Any]) -> Optional[Paper]:
        """富化论文 — 合并外部 API 获取的元数据到现有记录

        enrichment_data 可含: doi, citation_count, tldr, s2_id, openalex_id,
        oa_status, oa_pdf_url, venue, venue_ranking, fields_of_study 等
        """
        paper = self.get_by_uid(uid)
        if not paper:
            return None

        enrichment_fields = {
            "doi", "citation_count", "reference_count", "tldr", "s2_id",
            "openalex_id", "oa_status", "oa_pdf_url", "venue", "venue_ranking",
            "fields_of_study",
        }
        for key, value in enrichment_data.items():
            if key in enrichment_fields and value:
                setattr(paper, key, value)

        self.session.commit()
        return paper


class InteractionRepository:
    """交互记录仓库"""

    def __init__(self, session: Session):
        self.session = session

    def record(
        self,
        user_id: str,
        channel: str,
        query: str,
        response: str,
        intent: str = "",
    ) -> InteractionRecord:
        """记录交互"""
        record = InteractionRecord(
            user_id=user_id,
            channel=channel,
            query=query,
            response=response,
            intent=intent,
            created_at=datetime.now(timezone.utc),
        )
        self.session.add(record)
        self.session.commit()
        return record

    def get_recent(self, user_id: str, limit: int = 20) -> List[InteractionRecord]:
        """获取最近的交互记录"""
        stmt = (
            select(InteractionRecord)
            .where(InteractionRecord.user_id == user_id)
            .order_by(desc(InteractionRecord.created_at))
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())


class UserConfigRepository:
    """用户配置仓库"""

    def __init__(self, session: Session):
        self.session = session

    def get_or_create(self, user_id: str) -> UserConfig:
        """获取或创建用户配置"""
        config = self.session.execute(
            select(UserConfig).where(UserConfig.user_id == user_id)
        ).scalar_one_or_none()

        if not config:
            config = UserConfig(user_id=user_id)
            self.session.add(config)
            self.session.commit()

        return config

    def update_keywords(self, user_id: str, keywords: List[str]) -> UserConfig:
        """更新用户关注关键词"""
        config = self.get_or_create(user_id)
        config.keywords = keywords
        config.updated_at = datetime.now(timezone.utc)
        self.session.commit()
        return config

    def update_focus_areas(self, user_id: str, areas: List[str]) -> UserConfig:
        """更新用户关注领域"""
        config = self.get_or_create(user_id)
        config.focus_areas = areas
        config.updated_at = datetime.now(timezone.utc)
        self.session.commit()
        return config
