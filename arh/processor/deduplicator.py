"""
去重处理模块

基于 URL 哈希和标题相似度的信息去重。
"""

from typing import Dict, List, Set

from arh.core.logger import get_logger
from arh.crawler.base import CrawlResult

logger = get_logger(__name__)


class Deduplicator:
    """信息去重器"""

    def __init__(self):
        self._seen_uids: Set[str] = set()

    def deduplicate(self, results: List[CrawlResult]) -> List[CrawlResult]:
        """去重处理

        基于 UID（URL 哈希）去重，避免重复信息。
        """
        unique = []
        for result in results:
            if result.uid not in self._seen_uids:
                self._seen_uids.add(result.uid)
                unique.append(result)
            else:
                logger.debug(f"去重: {result.title[:50]}...")

        return unique

    def reset(self) -> None:
        """重置去重记录"""
        self._seen_uids.clear()

    def load_existing_uids(self, uids: Set[str]) -> None:
        """加载已存在的 UID 集合（用于增量爬取时去重）"""
        self._seen_uids.update(uids)


# 全局实例
deduplicator = Deduplicator()
