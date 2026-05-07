"""
HuggingFace Trending Papers 爬虫

通过 HuggingFace 公开 API 爬取近期热门论文信息。
主要使用 /api/daily_papers 端点获取每日精选论文，
同时通过 /api/papers/{arxiv_id} 获取论文详情。

特性：
- 基于公开 API，无需认证
- 支持分页获取
- 自动分类与持久化
- 反爬处理（请求间隔、重试）
"""

import asyncio
import time
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

import httpx

from arh.crawler.base import BaseCrawler, CrawlResult
from arh.core.logger import get_logger
from arh.core.events import event_bus

logger = get_logger(__name__)


class HuggingFaceCrawler(BaseCrawler):
    """HuggingFace Trending Papers 爬虫

    通过 HuggingFace 公开 API 获取近期热门论文：
    - /api/daily_papers?date=YYYY-MM-DD 获取指定日期的精选论文
    - /api/papers/{arxiv_id} 获取论文详情
    """

    source_name = "huggingface"
    category = "paper"

    BASE_URL = "https://huggingface.co"

    async def crawl(self) -> List[CrawlResult]:
        """爬取 HuggingFace Trending Papers"""
        logger.info("开始爬取 HuggingFace Trending Papers...")

        max_retries = self.config.get("max_retries", 3)
        retry_delay = self.config.get("retry_delay", 10)
        days_back = self.config.get("days_back", 3)  # 默认获取最近3天
        per_day_limit = self.config.get("per_day_limit", 20)  # 每天最多获取条数

        for attempt in range(1, max_retries + 1):
            try:
                results = []
                async with httpx.AsyncClient(
                    **self.get_httpx_client_kwargs(
                        timeout=60.0,
                        headers={"User-Agent": "ARH-Bot/0.1 (AI Research Helper)"},
                    ),
                ) as client:
                    # 逐天获取近期每日精选论文
                    for day_offset in range(days_back):
                        date = (datetime.now(timezone.utc) - timedelta(days=day_offset)).strftime("%Y-%m-%d")
                        daily_results = await self._fetch_daily_papers(
                            client, date, per_day_limit, page=1
                        )
                        results.extend(daily_results)

                        # 请求间隔，避免触发限流
                        await asyncio.sleep(1)

                # 去重（同一论文可能出现在多天）
                seen_urls = set()
                unique_results = []
                for r in results:
                    if r.url not in seen_urls:
                        seen_urls.add(r.url)
                        unique_results.append(r)

                # 关键词过滤
                filtered = [r for r in unique_results if self.filter_by_keywords(r)]

                self._last_crawl_time = time.time()
                logger.info(f"HuggingFace 爬取完成: {len(filtered)} 篇论文（原始 {len(unique_results)} 篇）")
                return filtered

            except Exception as e:
                logger.warning(f"HuggingFace 爬取失败 (尝试 {attempt}/{max_retries}): {e}")
                if attempt < max_retries:
                    await asyncio.sleep(retry_delay * attempt)
                else:
                    logger.error(f"HuggingFace 爬取失败: 重试 {max_retries} 次后仍失败")
                    return []

        return []

    async def _fetch_daily_papers(
        self,
        client: httpx.AsyncClient,
        date: str,
        limit: int = 20,
        page: int = 1,
    ) -> List[CrawlResult]:
        """获取指定日期的每日精选论文

        Args:
            client: httpx 异步客户端
            date: 日期字符串 YYYY-MM-DD
            limit: 每页数量
            page: 页码
        """
        url = f"{self.BASE_URL}/api/daily_papers"
        params = {"date": date, "page": page, "limit": limit}

        try:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPStatusError as e:
            logger.warning(f"HuggingFace API 返回 {e.response.status_code}: {url}")
            return []
        except Exception as e:
            logger.warning(f"HuggingFace API 请求失败: {e}")
            return []

        results = []
        items = data if isinstance(data, list) else data.get("results", [])

        for item in items:
            try:
                paper = item.get("paper", item)  # daily_papers 返回 {paper: {...}, upvotes: ...}
                upvotes = item.get("upvotes", 0)

                arxiv_id = paper.get("id", "")
                title = paper.get("title", "")
                abstract = paper.get("abstract", "")
                authors = [a.get("name", "") for a in paper.get("authors", []) if isinstance(a, dict)]
                # HuggingFace 论文页链接
                hf_url = f"{self.BASE_URL}/papers/{arxiv_id}"
                # arXiv 原始链接
                arxiv_url = paper.get("url", f"https://arxiv.org/abs/{arxiv_id}")

                # 提取发布时间
                published_at = paper.get("publishedAt", "")

                # 提取领域/分类
                areas = paper.get("area", "")
                if isinstance(areas, list):
                    areas = ", ".join(areas)

                result = CrawlResult(
                    source="huggingface",
                    category="paper",
                    title=title,
                    url=hf_url,
                    abstract=abstract.replace("\n", " ") if abstract else "",
                    authors=authors,
                    keywords=paper.get("categories", []),
                    metadata={
                        "arxiv_id": arxiv_id,
                        "arxiv_url": arxiv_url,
                        "upvotes": upvotes,
                        "published_at": published_at,
                        "date": date,
                        "area": areas,
                    },
                )
                results.append(result)

            except Exception as e:
                logger.debug(f"解析 HuggingFace 论文条目失败: {e}")
                continue

        logger.info(f"HuggingFace {date} 获取 {len(results)} 篇论文")
        return results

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
                    # 更新已有记录（如 upvotes 变化）
                    existing.extra_info = result.metadata
                    existing.updated_at = datetime.now(timezone.utc)
                else:
                    from arh.processor.classifier import classifier
                    sub_category = classifier.classify_domain(result.title, result.abstract)

                    # 解析发布时间
                    published_at = None
                    pub_str = result.metadata.get("published_at", "")
                    if pub_str:
                        try:
                            published_at = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
                        except (ValueError, TypeError):
                            pass

                    paper = Paper(
                        uid=result.uid,
                        title=result.title,
                        url=result.url,
                        abstract=result.abstract,
                        authors=result.authors,
                        keywords=result.keywords,
                        source="huggingface",
                        category="paper",
                        sub_category=sub_category,
                        extra_info=result.metadata,
                        published_at=published_at,
                        crawled_at=datetime.now(timezone.utc),
                    )
                    db_session.add(paper)
                    saved_count += 1

            db_session.commit()
            logger.info(f"HuggingFace 爬取结果保存: 新增 {saved_count} 篇, 更新 {len(results) - saved_count} 篇")
        else:
            saved_count = len(results)

        for result in results:
            await event_bus.publish("crawler.new_paper", result.to_dict())

        return saved_count
