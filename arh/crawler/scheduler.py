"""
爬取调度器

统一管理多平台爬虫的调度执行，
支持差异化频率配置和定时任务集成。
"""

import asyncio
from typing import Any, Dict, List, Optional, Type

from arh.core.config import get_config
from arh.core.events import event_bus
from arh.core.logger import get_logger
from arh.crawler.base import BaseCrawler, CrawlResult

logger = get_logger(__name__)


class CrawlScheduler:
    """爬取调度器

    管理所有注册的爬虫，按配置的频率执行爬取任务，
    将结果通过事件总线发布。
    """

    def __init__(self):
        self._crawlers: Dict[str, BaseCrawler] = {}
        self._running = False

    def register(self, crawler: BaseCrawler) -> None:
        """注册爬虫"""
        self._crawlers[crawler.source_name] = crawler
        logger.info(f"注册爬虫: {crawler.source_name}")

    def unregister(self, source_name: str) -> None:
        """注销爬虫"""
        self._crawlers.pop(source_name, None)

    async def crawl_all(self) -> Dict[str, List[CrawlResult]]:
        """执行所有已注册爬虫的爬取任务

        Returns:
            {source_name: [CrawlResult]} 字典
        """
        results: Dict[str, List[CrawlResult]] = {}
        config = get_config()
        enabled = config.crawler.enabled_platforms

        tasks = []
        for name, crawler in self._crawlers.items():
            if name in enabled:
                tasks.append(self._crawl_one(name, crawler))

        if tasks:
            crawl_results = await asyncio.gather(*tasks, return_exceptions=True)
            for i, (name, crawler) in enumerate(
                [(n, c) for n, c in self._crawlers.items() if n in enabled]
            ):
                if isinstance(crawl_results[i], Exception):
                    logger.error(f"爬虫执行失败: {name}, 错误: {crawl_results[i]}")
                    results[name] = []
                else:
                    results[name] = crawl_results[i]

        return results

    async def _crawl_one(self, name: str, crawler: BaseCrawler) -> List[CrawlResult]:
        """执行单个爬虫"""
        logger.info(f"开始爬取: {name}")
        try:
            results = await crawler.crawl()
            # 关键词过滤
            filtered = [r for r in results if crawler.filter_by_keywords(r)]
            logger.info(f"爬取完成: {name}, 原始 {len(results)} 条, 过滤后 {len(filtered)} 条")

            # 发布新内容事件
            for result in filtered:
                await event_bus.publish(f"crawler.new_{result.category}", result.to_dict())

            return filtered
        except Exception as e:
            logger.error(f"爬取失败: {name}, 错误: {e}")
            return []

    async def crawl_one(self, source_name: str) -> List[CrawlResult]:
        """执行指定爬虫"""
        crawler = self._crawlers.get(source_name)
        if not crawler:
            logger.warning(f"爬虫未注册: {source_name}")
            return []
        results = await self._crawl_one(source_name, crawler)
        return results


# 全局调度器实例
crawl_scheduler = CrawlScheduler()
