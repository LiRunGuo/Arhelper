"""
OpenAlex 爬虫

按用户关注领域爬取 OpenAlex trending 作品。
"""

import time
from datetime import datetime, timezone
from typing import Any, Dict, List

from arh.crawler.base import BaseCrawler, CrawlResult
from arh.core.logger import get_logger
from arh.core.events import event_bus

logger = get_logger(__name__)


class OpenAlexCrawler(BaseCrawler):
    """OpenAlex 学术作品爬虫"""

    source_name = "openalex"
    category = "paper"

    DEFAULT_QUERIES = [
        "large language model",
        "reinforcement learning from human feedback",
        "vision transformer",
    ]

    async def crawl(self) -> List[CrawlResult]:
        """爬取 OpenAlex 作品"""
        logger.info("开始爬取 OpenAlex 作品...")

        try:
            from arh.research.openalex_client import get_openalex_client
            oa = get_openalex_client()
        except ImportError:
            logger.warning("pyalex 包未安装，跳过 OpenAlex 爬取")
            return []

        queries = self.keywords or self.DEFAULT_QUERIES
        per_query_limit = self.config.get("per_query_limit", 10)

        all_results = []
        seen_ids = set()

        try:
            for query in queries:
                works = await oa.search_works(query=query, limit=per_query_limit)
                for w in works:
                    oa_id = w.get("openalex_id", "")
                    if oa_id and oa_id not in seen_ids:
                        seen_ids.add(oa_id)
                        result = self._work_to_crawl_result(w)
                        if self.filter_by_keywords(result):
                            all_results.append(result)

            self._last_crawl_time = time.time()
            logger.info(f"OpenAlex 爬取完成: {len(all_results)} 篇论文")
        except Exception as e:
            logger.error(f"OpenAlex 爬取失败: {e}")

        return all_results

    def _work_to_crawl_result(self, work: Dict[str, Any]) -> CrawlResult:
        """将 OpenAlex 作品转为 CrawlResult"""
        return CrawlResult(
            source="openalex",
            category="paper",
            title=work.get("title", "Untitled"),
            url=work.get("url", ""),
            abstract=work.get("abstract", ""),
            authors=work.get("authors", []),
            keywords=work.get("fields_of_study", []),
            metadata={
                "openalex_id": work.get("openalex_id", ""),
                "doi": work.get("doi", ""),
                "year": work.get("year"),
                "citation_count": work.get("citation_count", 0),
                "reference_count": work.get("reference_count", 0),
                "venue": work.get("venue", ""),
                "oa_status": work.get("oa_status", ""),
                "oa_pdf_url": work.get("oa_pdf_url", ""),
                "fields_of_study": work.get("fields_of_study", []),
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
                    existing.openalex_id = result.metadata.get("openalex_id", "") or existing.openalex_id
                    existing.citation_count = result.metadata.get("citation_count", 0) or existing.citation_count
                    existing.oa_status = result.metadata.get("oa_status", "") or existing.oa_status
                    existing.oa_pdf_url = result.metadata.get("oa_pdf_url", "") or existing.oa_pdf_url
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
                        source="openalex",
                        category="paper",
                        sub_category=sub_category,
                        doi=doi,
                        openalex_id=result.metadata.get("openalex_id", ""),
                        citation_count=result.metadata.get("citation_count", 0),
                        reference_count=result.metadata.get("reference_count", 0),
                        venue=result.metadata.get("venue", ""),
                        oa_status=result.metadata.get("oa_status", ""),
                        oa_pdf_url=result.metadata.get("oa_pdf_url", ""),
                        fields_of_study=result.metadata.get("fields_of_study", []),
                        extra_info=result.metadata,
                        published_at=published_at,
                        crawled_at=datetime.now(timezone.utc),
                    )
                    db_session.add(paper)
                    saved_count += 1

            db_session.commit()
            logger.info(f"OpenAlex 爬取结果保存: 新增 {saved_count} 篇")
        else:
            saved_count = len(results)

        for result in results:
            await event_bus.publish("crawler.new_paper", result.to_dict())

        return saved_count
