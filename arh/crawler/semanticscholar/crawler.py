"""
Semantic Scholar 爬虫

按用户关注领域爬取 S2 trending/recommended 论文。
"""

import time
from datetime import datetime, timezone
from typing import Any, Dict, List

from arh.crawler.base import BaseCrawler, CrawlResult
from arh.core.logger import get_logger
from arh.core.events import event_bus

logger = get_logger(__name__)


class SemanticScholarCrawler(BaseCrawler):
    """Semantic Scholar 论文爬虫

    按用户关注的关键词搜索 S2，获取带引用数、TLDR 的论文。
    """

    source_name = "semanticscholar"
    category = "paper"

    # 默认搜索的 AI 关键词
    DEFAULT_QUERIES = [
        "large language model",
        "reinforcement learning",
        "computer vision transformer",
    ]

    async def crawl(self) -> List[CrawlResult]:
        """爬取 S2 论文"""
        logger.info("开始爬取 Semantic Scholar 论文...")

        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()
        except ImportError:
            logger.warning("semanticscholar 包未安装，跳过 S2 爬取")
            return []

        queries = self.keywords or self.DEFAULT_QUERIES
        per_query_limit = self.config.get("per_query_limit", 10)
        max_retries = self.config.get("max_retries", 3)

        all_results = []
        seen_s2_ids = set()

        for attempt in range(1, max_retries + 1):
            try:
                for query in queries:
                    papers = await s2.search(query=query, limit=per_query_limit)
                    for p in papers:
                        s2_id = p.get("s2_id", "")
                        if s2_id and s2_id not in seen_s2_ids:
                            seen_s2_ids.add(s2_id)
                            result = self._paper_to_crawl_result(p)
                            if self.filter_by_keywords(result):
                                all_results.append(result)

                self._last_crawl_time = time.time()
                logger.info(f"S2 爬取完成: {len(all_results)} 篇论文")
                return all_results

            except Exception as e:
                logger.warning(f"S2 爬取失败 (尝试 {attempt}/{max_retries}): {e}")
                if attempt == max_retries:
                    logger.error(f"S2 爬取失败: 重试 {max_retries} 次后仍失败")
                    return []

        return []

    def _paper_to_crawl_result(self, paper: Dict[str, Any]) -> CrawlResult:
        """将 S2 论文数据转为 CrawlResult"""
        return CrawlResult(
            source="semanticscholar",
            category="paper",
            title=paper.get("title", "Untitled"),
            url=paper.get("url", ""),
            abstract=paper.get("abstract", ""),
            authors=[],  # S2 search 不返回作者，需单独查询
            keywords=paper.get("fields_of_study", []),
            metadata={
                "s2_id": paper.get("s2_id", ""),
                "doi": paper.get("doi", ""),
                "arxiv_id": paper.get("arxiv_id", ""),
                "citation_count": paper.get("citation_count", 0),
                "reference_count": paper.get("reference_count", 0),
                "tldr": paper.get("tldr", ""),
                "venue": paper.get("venue", ""),
                "year": paper.get("year"),
                "oa_pdf_url": paper.get("oa_pdf_url", ""),
            },
        )

    async def crawl_and_save(self, db_session=None) -> int:
        """爬取并保存到数据库"""
        results = await self.crawl()
        if not results:
            return 0

        saved_count = 0
        if db_session:
            from arh.data.models import Paper
            from sqlalchemy import select

            for result in results:
                # 优先用 DOI 查重，其次 URL
                doi = result.metadata.get("doi", "")
                existing = None
                if doi:
                    existing = db_session.execute(
                        select(Paper).where(Paper.doi == doi)
                    ).scalar_one_or_none()
                if not existing:
                    existing = db_session.execute(
                        select(Paper).where(Paper.url == result.url)
                    ).scalar_one_or_none()

                if existing:
                    # 更新富化字段
                    existing.s2_id = result.metadata.get("s2_id", "") or existing.s2_id
                    existing.citation_count = result.metadata.get("citation_count", 0) or existing.citation_count
                    existing.tldr = result.metadata.get("tldr", "") or existing.tldr
                    existing.venue = result.metadata.get("venue", "") or existing.venue
                    if doi:
                        existing.doi = doi
                else:
                    from arh.processor.classifier import classifier
                    sub_category = classifier.classify_domain(result.title, result.abstract)

                    year = result.metadata.get("year")
                    published_at = None
                    if year:
                        try:
                            published_at = datetime(year, 1, 1, tzinfo=timezone.utc)
                        except (ValueError, TypeError):
                            pass

                    paper = Paper(
                        uid=result.uid,
                        title=result.title,
                        url=result.url,
                        abstract=result.abstract,
                        authors=result.authors,
                        keywords=result.keywords,
                        source="semanticscholar",
                        category="paper",
                        sub_category=sub_category,
                        doi=doi,
                        s2_id=result.metadata.get("s2_id", ""),
                        citation_count=result.metadata.get("citation_count", 0),
                        reference_count=result.metadata.get("reference_count", 0),
                        tldr=result.metadata.get("tldr", ""),
                        venue=result.metadata.get("venue", ""),
                        oa_pdf_url=result.metadata.get("oa_pdf_url", ""),
                        fields_of_study=result.keywords,
                        extra_info=result.metadata,
                        published_at=published_at,
                        crawled_at=datetime.now(timezone.utc),
                    )
                    db_session.add(paper)
                    saved_count += 1

            db_session.commit()
            logger.info(f"S2 爬取结果保存: 新增 {saved_count} 篇")
        else:
            saved_count = len(results)

        for result in results:
            await event_bus.publish("crawler.new_paper", result.to_dict())

        return saved_count
