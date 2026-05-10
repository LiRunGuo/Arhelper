"""
DBLP 论文爬虫

爬取 DBLP 上用户关注领域的最新会议论文。
"""

import time
from datetime import datetime, timezone
from typing import Any, Dict, List

from arh.crawler.base import BaseCrawler, CrawlResult
from arh.core.logger import get_logger
from arh.core.events import event_bus

logger = get_logger(__name__)

# CCF 会议 ID → CCF 等级映射（常用会议）
_CCF_RANKING = {
    "iclr": "A", "neurips": "A", "icml": "A", "cvpr": "A", "iccv": "A",
    "eccv": "A", "aaai": "A", "ijcai": "A", "acl": "A", "emnlp": "A",
    "naacl": "A", "sigir": "A", "www": "A", "kdd": "A", "vldb": "A",
    "sigmod": "A", "icde": "A", "sosp": "A", "osdi": "A", "sigcomm": "A",
    "infocom": "B", "coling": "B", "wacv": "B", "recsys": "B",
}


class DBLPCrawler(BaseCrawler):
    """DBLP 论文爬虫

    通过 DBLP API 爬取用户关注领域的最新会议论文。
    """

    source_name = "dblp"
    category = "paper"

    DEFAULT_QUERIES = [
        "large language model",
        "vision transformer",
        "reinforcement learning",
    ]

    async def crawl(self) -> List[CrawlResult]:
        """爬取 DBLP 论文"""
        logger.info("开始爬取 DBLP 论文...")

        try:
            from arh.research.dblp_client import get_dblp_client
            dblp = get_dblp_client()
        except ImportError:
            logger.warning("httpx 未安装，跳过 DBLP 爬取")
            return []

        queries = self.keywords or self.DEFAULT_QUERIES
        per_query_limit = self.config.get("per_query_limit", 10)

        all_results = []
        seen_titles = set()

        try:
            for query in queries:
                papers = await dblp.search(query=query, limit=per_query_limit)
                for p in papers:
                    title = p.get("title", "")
                    # 去重
                    title_key = title.lower().strip()[:80]
                    if title_key and title_key in seen_titles:
                        continue
                    seen_titles.add(title_key)

                    result = self._paper_to_crawl_result(p)
                    if self.filter_by_keywords(result):
                        all_results.append(result)

            self._last_crawl_time = time.time()
            logger.info(f"DBLP 爬取完成: {len(all_results)} 篇论文")
        except Exception as e:
            logger.error(f"DBLP 爬取失败: {e}")

        return all_results

    def _paper_to_crawl_result(self, paper: Dict[str, Any]) -> CrawlResult:
        """将 DBLP 论文转为 CrawlResult"""
        venue = paper.get("venue", "")
        venue_ranking = _CCF_RANKING.get(venue.lower(), "")

        return CrawlResult(
            source="dblp",
            category="paper",
            title=paper.get("title", "Untitled"),
            url=paper.get("url", ""),
            abstract=paper.get("abstract", ""),
            authors=paper.get("authors", []),
            keywords=[venue] if venue else [],
            metadata={
                "year": paper.get("year"),
                "venue": venue,
                "doi": paper.get("doi", ""),
                "type": paper.get("type", ""),
                "venue_ranking": venue_ranking,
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
                # 检查是否已存在
                stmt = select(Paper).where(Paper.uid == result.uid)
                existing = db_session.execute(stmt).scalar_one_or_none()

                if existing:
                    existing.title = result.title
                    existing.abstract = result.abstract
                    existing.authors = result.authors
                    existing.keywords = result.keywords
                    existing.extra_info = result.metadata
                    existing.updated_at = datetime.now(timezone.utc)
                else:
                    from arh.processor.classifier import classifier
                    sub_category = classifier.classify_domain(result.title, result.abstract)

                    year = result.metadata.get("year")
                    published_at = None
                    if year:
                        try:
                            published_at = datetime(int(year), 1, 1, tzinfo=timezone.utc)
                        except (ValueError, TypeError):
                            pass

                    paper = Paper(
                        uid=result.uid,
                        title=result.title,
                        url=result.url,
                        abstract=result.abstract,
                        authors=result.authors,
                        keywords=result.keywords,
                        source="dblp",
                        category="paper",
                        sub_category=sub_category,
                        extra_info=result.metadata,
                        published_at=published_at,
                        crawled_at=datetime.now(timezone.utc),
                    )
                    db_session.add(paper)
                    saved_count += 1

            db_session.commit()
            logger.info(f"DBLP 爬取结果保存: 新增 {saved_count} 篇")
        else:
            saved_count = len(results)

        for result in results:
            await event_bus.publish("crawler.new_paper", result.to_dict())

        return saved_count
