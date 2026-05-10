"""
DBLP API 客户端

提供论文搜索和作者搜索功能。
参考: https://dblp.org/faq/How+to+use+the+dblp+search+API.html

速率限制: ~1 req/s（无官方限制，但建议保守请求）
"""

from typing import Any, Dict, List, Optional

from arh.research.api_client import AcademicAPIClient
from arh.core.logger import get_logger

logger = get_logger(__name__)


class DBLPClient(AcademicAPIClient):
    """DBLP API 客户端"""

    source_name = "dblp"
    base_url = "https://dblp.org/search"

    def __init__(self, **kwargs):
        super().__init__(rate_limit=1.0, **kwargs)

    async def search(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        """搜索论文

        Args:
            query: 搜索关键词
            limit: 返回数量 (max 1000)

        Returns:
            标准化的论文列表
        """
        url = f"{self.base_url}/publ/api"
        params = {
            "q": query,
            "format": "json",
            "h": min(limit, 1000),
        }

        data = await self.get(url, params=params)
        if not data:
            return []

        hits = data.get("result", {}).get("hits", {})
        hit_list = hits.get("hit", [])

        if isinstance(hit_list, dict):
            hit_list = [hit_list]

        return [self._normalize_publication(h) for h in hit_list if h.get("info")]

    async def search_by_author(self, author: str, limit: int = 10) -> List[Dict[str, Any]]:
        """按作者搜索

        Args:
            author: 作者姓名
            limit: 返回数量

        Returns:
            标准化的论文列表
        """
        url = f"{self.base_url}/author/api"
        params = {
            "q": author,
            "format": "json",
            "h": min(limit, 1000),
        }

        data = await self.get(url, params=params)
        if not data:
            return []

        hits = data.get("result", {}).get("hits", {})
        hit_list = hits.get("hit", [])

        if isinstance(hit_list, dict):
            hit_list = [hit_list]

        return [self._normalize_author(h) for h in hit_list if h.get("info")]

    async def get_author_papers(self, author_pid: str, limit: int = 100) -> List[Dict[str, Any]]:
        """获取指定作者发表的论文

        Args:
            author_pid: DBLP 作者 PID (如 "k/JohnKleinberg")
            limit: 返回数量

        Returns:
            标准化的论文列表
        """
        url = f"https://dblp.org/pid/{author_pid}.json"
        params = {}  # DBLP author PID API 不支持分页参数

        data = await self.get(url, params=params, use_cache=True)
        if not data:
            return []

        publications = data.get("publications", []) or []
        results = []
        for pub in publications[:limit]:
            info = pub.get("info", {})
            results.append(self._normalize_publication_info(info))

        return results

    def _normalize_publication(self, hit: Dict[str, Any]) -> Dict[str, Any]:
        """标准化搜索结果中的论文数据"""
        info = hit.get("info", {})
        return self._normalize_publication_info(info)

    def _normalize_publication_info(self, info: Dict[str, Any]) -> Dict[str, Any]:
        """标准化论文信息为统一格式"""
        # 作者
        authors_data = info.get("authors", {}).get("author", [])
        if isinstance(authors_data, dict):
            authors_data = [authors_data]
        authors = [a.get("text", "") for a in authors_data if a.get("text")]

        # 出版物类型
        pub_type = info.get("type", "")
        type_map = {
            "Conference and Workshop Papers": "Conference",
            "Journal Articles": "Journal",
            "Informal and Refereed Publications": "Article",
            "Books and Theses": "Book",
            "Editorials": "Editorial",
            "Reference Works": "Reference",
        }
        normalized_type = type_map.get(pub_type, pub_type or "Article")

        # URL
        url = info.get("url", "")
        if not url:
            ee = info.get("ee", "")
            url = ee if isinstance(ee, str) else ""

        # DOI
        doi = info.get("doi", "")
        if not doi:
            ee = info.get("ee", "")
            if isinstance(ee, str) and "doi.org" in ee:
                doi = ee.split("doi.org/")[-1]

        # 年份
        year = info.get("year", "")
        try:
            year = int(year) if year else None
        except (ValueError, TypeError):
            year = None

        return {
            "title": info.get("title", ""),
            "url": url,
            "authors": authors,
            "year": year,
            "venue": info.get("venue", ""),
            "doi": doi,
            "type": normalized_type,
            "source": "dblp",
        }

    def _normalize_author(self, hit: Dict[str, Any]) -> Dict[str, Any]:
        """标准化搜索结果中的作者数据"""
        info = hit.get("info", {})
        return {
            "name": info.get("name", ""),
            "url": info.get("url", ""),
            "notes": info.get("notes", {}),
            "source": "dblp",
        }


# 全局单例
_dblp_client: Optional[DBLPClient] = None


def get_dblp_client() -> DBLPClient:
    """获取 DBLP 客户端单例"""
    global _dblp_client
    if _dblp_client is None:
        _dblp_client = DBLPClient()
    return _dblp_client
