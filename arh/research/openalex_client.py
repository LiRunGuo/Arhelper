"""
OpenAlex API 客户端

240M+ 学术作品，提供语义搜索、主题分类、机构数据等。
参考: https://docs.openalex.org/

速率限制: 100K credits/day (free API key), 100 req/s max
"""

from typing import Any, Dict, List, Optional

from arh.research.api_client import AcademicAPIClient
from arh.core.logger import get_logger

logger = get_logger(__name__)


class OpenAlexClient(AcademicAPIClient):
    """OpenAlex API 客户端"""

    source_name = "openalex"
    base_url = "https://api.openalex.org"

    def __init__(self, email: str = "", api_key: str = "", **kwargs):
        super().__init__(rate_limit=0.01, cache_ttl=3600, **kwargs)
        self._email = email
        self._api_key = api_key

    def _default_params(self) -> Dict[str, str]:
        params = {}
        if self._email:
            params["mailto"] = self._email
        if self._api_key:
            params["api_key"] = self._api_key
        return params

    async def search_works(
        self, query: str, limit: int = 10, filters: Dict[str, str] = None,
    ) -> List[Dict[str, Any]]:
        """搜索学术作品"""
        params = {
            **self._default_params(),
            "search": query,
            "per_page": min(limit, 50),
        }
        if filters:
            params["filter"] = ",".join(f"{k}:{v}" for k, v in filters.items())

        url = f"{self.base_url}/works"
        data = await self.get(url, params=params)
        if not data:
            return []

        results = data.get("results", [])
        return [self._normalize_work(w) for w in results if w.get("id")]

    async def get_work(self, openalex_id: str) -> Optional[Dict[str, Any]]:
        """获取单个作品详情"""
        # 确保有 OpenAlex ID 前缀
        if not openalex_id.startswith("https://"):
            openalex_id = f"https://openalex.org/{openalex_id}"

        url = f"{self.base_url}/works/{openalex_id}"
        params = self._default_params()
        data = await self.get(url, params=params)
        if not data:
            return None
        return self._normalize_work(data)

    async def get_work_by_doi(self, doi: str) -> Optional[Dict[str, Any]]:
        """按 DOI 获取作品"""
        url = f"{self.base_url}/works/doi:{doi}"
        params = self._default_params()
        data = await self.get(url, params=params)
        if not data:
            return None
        return self._normalize_work(data)

    async def get_related_works(self, openalex_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        """获取相关作品（基于引用图谱的相似性）"""
        if not openalex_id.startswith("https://"):
            openalex_id = f"https://openalex.org/{openalex_id}"

        params = {**self._default_params(), "per_page": min(limit, 50)}
        url = f"{self.base_url}/works?filter=cites:{openalex_id}"
        data = await self.get(url, params=params)
        if not data:
            return []

        results = data.get("results", [])
        return [self._normalize_work(w) for w in results if w.get("id")]

    async def search_by_author(self, author: str, limit: int = 10) -> List[Dict[str, Any]]:
        """按作者搜索作品"""
        params = {
            **self._default_params(),
            "search": author,
            "per_page": min(limit, 50),
        }
        url = f"{self.base_url}/authors"
        data = await self.get(url, params=params)
        if not data:
            return []

        results = data.get("results", [])
        return [self._normalize_author(a) for a in results if a.get("id")]

    def _normalize_work(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        """标准化 OpenAlex 作品为统一格式"""
        # 提取 OpenAlex ID (格式: https://openalex.org/W1234)
        oa_id = raw.get("id", "")
        if oa_id and "/" in oa_id:
            oa_id = oa_id.split("/")[-1]

        # 提取 DOI
        doi = raw.get("doi", "") or ""
        if doi and doi.startswith("https://doi.org/"):
            doi = doi.replace("https://doi.org/", "")

        # 提取摘要（OpenAlex 用倒排索引格式）
        abstract = self._extract_abstract(raw.get("abstract_inverted_index"))

        # 提取作者
        authorships = raw.get("authorships") or []
        authors = []
        for a in authorships[:20]:
            author_obj = a.get("author", {})
            name = author_obj.get("display_name", "")
            if name:
                authors.append(name)

        # 提取主题
        topics = raw.get("topics") or []
        topic_names = [t.get("display_name", "") for t in topics[:3] if t.get("display_name")]

        # 提取引用文献（outgoing references）
        referenced_works = raw.get("referenced_works") or []

        # 提取年份
        year = raw.get("publication_year")

        # 提取 venue
        primary_location = raw.get("primary_location") or {}
        source = primary_location.get("source") or {}
        venue_name = source.get("display_name", "") or raw.get("type", "")

        return {
            "openalex_id": oa_id,
            "title": raw.get("title", "") or "",
            "abstract": abstract,
            "url": raw.get("id", ""),  # OpenAlex URL as canonical URL
            "doi": doi,
            "authors": authors,
            "year": year,
            "citation_count": raw.get("cited_by_count", 0) or 0,
            "reference_count": raw.get("referenced_works_count", 0) or 0,
            "venue": venue_name,
            "fields_of_study": topic_names,
            "oa_status": raw.get("open_access", {}).get("oa_status", "") or "",
            "oa_pdf_url": raw.get("open_access", {}).get("oa_url", "") or "",
            "referenced_works": referenced_works[:20],
            "source": "openalex",
        }

    @staticmethod
    def _extract_abstract(inverted_index: Optional[Dict]) -> str:
        """将 OpenAlex 倒排索引摘要转为纯文本"""
        if not inverted_index:
            return ""
        word_positions = []
        for word, positions in inverted_index.items():
            for pos in positions:
                word_positions.append((pos, word))
        word_positions.sort(key=lambda x: x[0])
        return " ".join(w for _, w in word_positions)

    @staticmethod
    def _normalize_author(raw: Dict[str, Any]) -> Dict[str, Any]:
        """标准化作者数据"""
        oa_id = raw.get("id", "")
        if oa_id and "/" in oa_id:
            oa_id = oa_id.split("/")[-1]
        return {
            "openalex_id": oa_id,
            "name": raw.get("display_name", ""),
            "works_count": raw.get("works_count", 0),
            "cited_by_count": raw.get("cited_by_count", 0),
            "institution": (raw.get("last_known_institutions") or [{}])[0].get("display_name", "") if raw.get("last_known_institutions") else "",
        }


# 全局单例
_openalex_client: Optional[OpenAlexClient] = None


def get_openalex_client() -> OpenAlexClient:
    """获取 OpenAlex 客户端单例"""
    global _openalex_client
    if _openalex_client is None:
        email = ""
        try:
            from arh.core.config import get_config
            config = get_config()
            email = config.crawler.openalex_email
        except Exception:
            pass
        if not email:
            import os
            email = os.environ.get("ARH_OPENALEX_EMAIL", "")
        if not email:
            email = os.environ.get("OPENALEX_EMAIL", "")
        _openalex_client = OpenAlexClient(email=email)
    return _openalex_client
