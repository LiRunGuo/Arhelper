"""
爬虫基础框架

提供统一的爬虫基类和爬取调度器，
支持多平台爬虫的统一管理和增量爬取。
"""

import hashlib
import time
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional

from arh.core.events import event_bus
from arh.core.logger import get_logger

logger = get_logger(__name__)


class CrawlResult:
    """爬取结果封装"""

    def __init__(
        self,
        source: str,
        category: str,
        title: str,
        url: str,
        abstract: str = "",
        authors: List[str] = None,
        keywords: List[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        crawled_at: Optional[float] = None,
    ):
        self.source = source
        self.category = category  # paper / model / project / trend
        self.title = title
        self.url = url
        self.abstract = abstract
        self.authors = authors or []
        self.keywords = keywords or []
        self.metadata = metadata or {}
        self.crawled_at = crawled_at or time.time()
        # 生成唯一 ID（基于 URL 哈希，用于去重）
        self.uid = hashlib.md5(url.encode()).hexdigest()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "uid": self.uid,
            "source": self.source,
            "category": self.category,
            "title": self.title,
            "url": self.url,
            "abstract": self.abstract,
            "authors": self.authors,
            "keywords": self.keywords,
            "metadata": self.metadata,
            "crawled_at": self.crawled_at,
        }


class BaseCrawler(ABC):
    """爬虫基类

    所有平台爬虫必须继承此类，实现统一爬取接口。
    支持：
    - 增量爬取（基于上次爬取时间）
    - 关键词过滤
    - 版权合规（仅爬取摘要/元信息，不存储全文）
    """

    source_name: str = "base"
    category: str = "paper"  # paper / model / project / trend

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.keywords = config.get("keywords", [])
        self.incremental = config.get("incremental", True)
        self._last_crawl_time: Optional[float] = None

    @staticmethod
    def get_httpx_client_kwargs(**overrides) -> Dict[str, Any]:
        """获取 httpx.AsyncClient 的通用 kwargs（含代理支持）

        所有爬虫创建 httpx 客户端时都应使用此方法，
        以确保统一代理配置。

        Args:
            **overrides: 覆盖默认值的参数

        Returns:
            传给 httpx.AsyncClient 的 kwargs 字典
        """
        import os
        kwargs: Dict[str, Any] = {
            "timeout": 60.0,
            "follow_redirects": True,
            "http1": True,
            "http2": False,  # HTTP/2 通过代理时易断连，禁用
        }
        proxy_url = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
        if proxy_url:
            kwargs["proxy"] = proxy_url
        kwargs.update(overrides)
        return kwargs

    @abstractmethod
    async def crawl(self) -> List[CrawlResult]:
        """执行爬取

        Returns:
            爬取结果列表
        """
        pass

    def filter_by_keywords(self, result: CrawlResult) -> bool:
        """关键词过滤

        若未设置关键词，则不过滤；若设置了关键词，
        则标题或摘要中至少包含一个关键词才保留。
        """
        if not self.keywords:
            return True

        text = f"{result.title} {result.abstract}".lower()
        return any(kw.lower() in text for kw in self.keywords)

    def set_last_crawl_time(self, timestamp: float) -> None:
        """设置上次爬取时间（用于增量爬取）"""
        self._last_crawl_time = timestamp

    @property
    def last_crawl_time(self) -> Optional[float]:
        return self._last_crawl_time
