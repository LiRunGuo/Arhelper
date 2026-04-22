"""
Arxiv 爬虫（完整实现）

基于 Arxiv API 爬取 AI 领域论文信息，支持增量爬取和数据库持久化。
"""

import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from arh.crawler.base import BaseCrawler, CrawlResult
from arh.core.logger import get_logger
from arh.core.events import event_bus

logger = get_logger(__name__)


class ArxivCrawler(BaseCrawler):
    """Arxiv 论文爬虫

    完整实现：
    - 基于 Arxiv API 的论文元信息爬取
    - 增量爬取（基于上次爬取时间）
    - 关键词过滤
    - 爬取结果直接持久化到数据库
    - 反爬处理（请求间隔、User-Agent）
    """

    source_name = "arxiv"
    category = "paper"

    # AI 相关分类
    AI_CATEGORIES = ["cs.AI", "cs.CL", "cs.CV", "cs.LG", "cs.NE", "cs.IR"]

    async def crawl(self) -> List[CrawlResult]:
        """爬取 Arxiv 论文"""
        logger.info("开始爬取 Arxiv 论文...")

        try:
            import arxiv
        except ImportError:
            logger.warning("arxiv 包未安装，请运行: pip install arxiv")
            return []

        max_retries = self.config.get("max_retries", 3)
        retry_delay = self.config.get("retry_delay", 30)  # Arxiv 建议请求间隔 ≥3秒

        for attempt in range(1, max_retries + 1):
            try:
                # 构建搜索查询
                query = self._build_query()
                max_results = self.config.get("max_results", 20)

                # 请求前等待（反爬策略：Arxiv 要求间隔 ≥3秒）
                if attempt > 1:
                    import asyncio
                    wait = retry_delay * attempt
                    logger.info(f"第 {attempt} 次重试，等待 {wait} 秒...")
                    await asyncio.sleep(wait)

                search = arxiv.Search(
                    query=query,
                    max_results=max_results,
                    sort_by=arxiv.SortCriterion.SubmittedDate,
                )

                results = []
                for paper in search.results():
                    # 增量爬取：跳过旧论文
                    if self.incremental and self._last_crawl_time:
                        published = paper.published
                        if published and published.timestamp() < self._last_crawl_time:
                            continue

                    result = CrawlResult(
                        source="arxiv",
                        category="paper",
                        title=paper.title,
                        url=paper.entry_id,
                        abstract=paper.summary.replace("\n", " ") if paper.summary else "",
                        authors=[a.name for a in paper.authors] if paper.authors else [],
                        keywords=list(paper.categories) if paper.categories else [],
                        metadata={
                            "published": paper.published.isoformat() if paper.published else "",
                            "updated": paper.updated.isoformat() if paper.updated else "",
                            "pdf_url": paper.pdf_url or "",
                            "comment": paper.comment or "",
                            "primary_category": paper.primary_category or "",
                            "links": [str(link) for link in paper.links] if paper.links else [],
                        },
                    )

                    # 关键词过滤
                    if self.filter_by_keywords(result):
                        results.append(result)

                # 更新爬取时间
                self._last_crawl_time = time.time()

                logger.info(f"Arxiv 爬取完成: {len(results)} 篇论文（增量模式: {self.incremental}）")
                return results

            except Exception as e:
                if "429" in str(e) or "rate" in str(e).lower():
                    logger.warning(f"Arxiv API 限流 (尝试 {attempt}/{max_retries}): {e}")
                    if attempt == max_retries:
                        logger.error(f"Arxiv 爬取失败: 重试 {max_retries} 次后仍被限流")
                        return []
                    continue
                else:
                    logger.error(f"Arxiv 爬取失败: {e}")
                    return []

        return []

    def _build_query(self) -> str:
        """构建 Arxiv 搜索查询"""
        cat_query = " OR ".join(f"cat:{cat}" for cat in self.AI_CATEGORIES)

        if self.keywords:
            keyword_query = " OR ".join(f'"{kw}"' for kw in self.keywords)
            return f"({keyword_query}) AND ({cat_query})"

        return cat_query

    async def crawl_and_save(self, db_session=None) -> int:
        """爬取并保存到数据库

        Args:
            db_session: SQLAlchemy 数据库会话

        Returns:
            新增论文数量
        """
        results = await self.crawl()
        if not results:
            return 0

        saved_count = 0
        if db_session:
            from arh.data.models import Paper
            from sqlalchemy import select

            for result in results:
                # 检查是否已存在
                stmt = select(Paper).where(Paper.uid == result.uid)
                existing = db_session.execute(stmt).scalar_one_or_none()

                if existing:
                    # 更新已有记录
                    existing.title = result.title
                    existing.abstract = result.abstract
                    existing.authors = result.authors
                    existing.keywords = result.keywords
                    existing.extra_info = result.metadata
                    existing.updated_at = datetime.now(timezone.utc)
                else:
                    # 新增记录
                    from arh.processor.classifier import classifier
                    sub_category = classifier.classify_domain(result.title, result.abstract)

                    paper = Paper(
                        uid=result.uid,
                        title=result.title,
                        url=result.url,
                        abstract=result.abstract,
                        authors=result.authors,
                        keywords=result.keywords,
                        source="arxiv",
                        category="paper",
                        sub_category=sub_category,
                        extra_info=result.metadata,
                        published_at=datetime.fromisoformat(result.metadata.get("published", "").replace("Z", "+00:00")) if result.metadata.get("published") else None,
                        crawled_at=datetime.now(timezone.utc),
                    )
                    db_session.add(paper)
                    saved_count += 1

            db_session.commit()
            logger.info(f"Arxiv 爬取结果保存: 新增 {saved_count} 篇, 更新 {len(results) - saved_count} 篇")
        else:
            saved_count = len(results)

        # 发布事件
        for result in results:
            await event_bus.publish("crawler.new_paper", result.to_dict())

        return saved_count
