"""
Crossref API 客户端

DOI 元数据富化，提供引用文献、作者 ORCID、基金信息等。
50 req/s (polite pool with email)。

参考: https://api.crossref.org
"""

from typing import Any, Dict, List, Optional

from arh.research.api_client import AcademicAPIClient
from arh.core.logger import get_logger

logger = get_logger(__name__)


class CrossrefClient(AcademicAPIClient):
    """Crossref DOI 元数据客户端"""

    source_name = "crossref"
    base_url = "https://api.crossref.org/works"

    def __init__(self, email: str = "", **kwargs):
        super().__init__(rate_limit=0.02, cache_ttl=86400, **kwargs)
        self._email = email

    def _default_params(self) -> Dict[str, str]:
        params = {"rows": "1"}
        if self._email:
            params["mailto"] = self._email
        return params

    async def get_work(self, doi: str) -> Optional[Dict[str, Any]]:
        """通过 DOI 获取作品元数据"""
        url = f"{self.base_url}/{doi}"
        params = {}
        if self._email:
            params["mailto"] = self._email

        data = await self.get(url, params=params)
        if not data:
            return None

        # Crossref 返回 {"status": "ok", "message": {...}}
        message = data.get("message", {})
        if not message:
            return None

        return self._normalize_work(message)

    async def get_references(self, doi: str, limit: int = 20) -> List[Dict[str, Any]]:
        """获取论文的引用文献列表（outgoing references）"""
        url = f"{self.base_url}/{doi}"
        params = {**self._default_params(), "rows": str(limit)}

        data = await self.get(url, params=params)
        if not data:
            return []

        message = data.get("message", {})
        refs = message.get("reference", []) or []
        results = []
        for ref in refs[:limit]:
            results.append({
                "doi": ref.get("DOI", ""),
                "title": ref.get("article-title", "") or ref.get("unstructured", ""),
                "year": ref.get("year", ""),
            })
        return results

    async def get_venue_info(self, issn: str) -> Optional[Dict[str, Any]]:
        """通过 ISSN 获取期刊/会议信息"""
        url = f"https://api.crossref.org/journals/{issn}"
        params = {}
        if self._email:
            params["mailto"] = self._email

        data = await self.get(url, params=params)
        if not data:
            return None

        message = data.get("message", {})
        return {
            "title": message.get("title", ""),
            "issn": message.get("ISSN", []),
            "publisher": message.get("publisher", ""),
        }

    def _normalize_work(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        """标准化 Crossref 作品为统一格式"""
        # 提取作者
        authors_raw = raw.get("author", []) or []
        authors = []
        for a in authors_raw:
            given = a.get("given", "")
            family = a.get("family", "")
            name = f"{given} {family}".strip() if given else family
            if name:
                authors.append(name)

        # 提取年份
        published = raw.get("published-print") or raw.get("published-online") or {}
        date_parts = published.get("date-parts", [[]])
        year = date_parts[0][0] if date_parts and date_parts[0] else None

        # 提取 venue
        container = raw.get("container-title", []) or []
        venue = container[0] if container else ""

        # 提取引用数
        citation_count = raw.get("is-referenced-by-count", 0) or 0
        reference_count = raw.get("references-count", 0) or 0

        return {
            "doi": raw.get("DOI", ""),
            "title": (raw.get("title", []) or [""])[0],
            "authors": authors,
            "year": year,
            "venue": venue,
            "citation_count": citation_count,
            "reference_count": reference_count,
            "publisher": raw.get("publisher", ""),
            "type": raw.get("type", ""),
            "source": "crossref",
        }


# 全局单例
_crossref_client: Optional[CrossrefClient] = None


def get_crossref_client() -> CrossrefClient:
    """获取 Crossref 客户端单例"""
    global _crossref_client
    if _crossref_client is None:
        email = ""
        try:
            from arh.core.config import get_config
            config = get_config()
            email = config.crawler.crossref_email
        except Exception:
            pass
        if not email:
            import os
            email = os.environ.get("ARH_CROSSREF_EMAIL", "")
        if not email:
            email = os.environ.get("CROSSREF_EMAIL", "")
        _crossref_client = CrossrefClient(email=email)
    return _crossref_client
