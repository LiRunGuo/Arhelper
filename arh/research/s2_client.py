"""
Semantic Scholar API 客户端

提供论文搜索、引用追踪、TLDR、推荐等功能。
参考: https://api.semanticscholar.org/api-docs/

速率限制:
- 无 API key: ~1 req/s
- 有 API key: ~10 req/s (free key at semanticscholar.org/product/api)
"""

import re
from typing import Any, Dict, List, Optional

from arh.research.api_client import AcademicAPIClient, APIRequestError
from arh.core.logger import get_logger

logger = get_logger(__name__)

# S2 API 默认返回字段
_DEFAULT_FIELDS = "paperId,title,abstract,url,year,citationCount,referenceCount," \
                  "fieldsOfStudy,venue,openAccessPdf,tldr,externalIds"

_CITATION_FIELDS = "paperId,title,url,year,citationCount,venue,citationStyles"


class SemanticScholarClient(AcademicAPIClient):
    """Semantic Scholar API 客户端"""

    source_name = "semanticscholar"
    base_url = "https://api.semanticscholar.org/graph/v1"

    # 常见占位符 API key，不应发送给 S2
    _PLACEHOLDER_KEYS = {"your-key", "xxx", "placeholder", "changeme", "test"}

    def __init__(self, api_key: str = "", **kwargs):
        # 过滤占位符 key，避免 403
        if api_key and api_key.lower().strip() in self._PLACEHOLDER_KEYS:
            api_key = ""
        # 无 Key 时更保守（3s），避免频繁 429；有 Key 时 0.1s
        super().__init__(rate_limit=3.0 if not api_key else 0.1, **kwargs)
        self._api_key = api_key

    def _default_headers(self) -> Dict[str, str]:
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["x-api-key"] = self._api_key
        return headers

    def _normalize_paper_id(self, paper_id: str) -> str:
        """将各种论文 ID 格式转为 S2 可接受的格式

        支持:
        - Arxiv ID → "ARXIV:2604.20795"
        - DOI → "DOI:10.xxxx"
        - ACL ID → "ACL:P24-1234"
        - PMID → "PMID:12345678"
        - 纯 S2 CorpusId → "CorpusId:12345"
        - URL → 从 URL 中提取
        """
        paper_id = paper_id.strip()

        # 从 URL 提取
        if "arxiv.org" in paper_id:
            match = re.search(r'(\d{4}\.\d{4,5}(?:v\d+)?)', paper_id)
            if match:
                return f"ARXIV:{match.group(1)}"
        if "semanticscholar.org" in paper_id:
            match = re.search(r'/paper/([a-f0-9]{40})', paper_id)
            if match:
                return match.group(1)
        if "doi.org" in paper_id or paper_id.startswith("10."):
            match = re.search(r'(10\.\d{4,}/\S+)', paper_id)
            if match:
                return f"DOI:{match.group(1)}"

        # 已经是 S2 格式
        if paper_id.startswith(("ARXIV:", "DOI:", "ACL:", "PMID:", "CorpusId:")):
            return paper_id

        # 纯数字可能是 CorpusId
        if paper_id.isdigit():
            return f"CorpusId:{paper_id}"

        # 40 字符 hex = S2 paper ID
        if re.match(r'^[a-f0-9]{40}$', paper_id):
            return paper_id

        # 可能是 Arxiv ID
        if re.match(r'\d{4}\.\d{4,5}', paper_id):
            return f"ARXIV:{paper_id}"

        return paper_id

    async def search(
        self, query: str, limit: int = 10, offset: int = 0,
        fields: str = _DEFAULT_FIELDS, year: str = "",
    ) -> List[Dict[str, Any]]:
        """搜索论文

        Args:
            query: 搜索关键词
            limit: 返回数量 (max 100)
            offset: 偏移量
            fields: 返回字段
            year: 年份过滤 (e.g., "2023-2025")
        """
        params = {
            "query": query,
            "limit": min(limit, 100),
            "offset": offset,
            "fields": fields,
        }
        if year:
            params["year"] = year

        url = f"{self.base_url}/paper/search"
        data = await self.get(url, params=params, headers=self._default_headers())
        if not data:
            return []

        papers = data.get("data", [])
        return [self._normalize_paper(p) for p in papers]

    async def get_paper(
        self, paper_id: str, fields: str = _DEFAULT_FIELDS,
    ) -> Optional[Dict[str, Any]]:
        """获取单篇论文详情

        paper_id 支持: S2 ID, ARXIV:xxx, DOI:xxx, ACL:xxx, PMID:xxx, CorpusId:xxx
        """
        pid = self._normalize_paper_id(paper_id)
        url = f"{self.base_url}/paper/{pid}"
        params = {"fields": fields}

        data = await self.get(url, params=params, headers=self._default_headers())
        if data is None:
            raise APIRequestError("semanticscholar", 0, "论文详情请求失败，可能是 API 不可用或 API key 无效")
        return self._normalize_paper(data)

    async def get_citations(
        self, paper_id: str, limit: int = 100, offset: int = 0,
        fields: str = _CITATION_FIELDS,
    ) -> List[Dict[str, Any]]:
        """获取引用该论文的论文列表（谁引用了我）"""
        pid = self._normalize_paper_id(paper_id)
        url = f"{self.base_url}/paper/{pid}/citations"
        params = {
            "limit": min(limit, 1000),
            "offset": offset,
            "fields": fields,
        }

        data = await self.get(url, params=params, headers=self._default_headers())
        if data is None:
            raise APIRequestError("semanticscholar", 0, "引用数据请求失败，可能是 API 不可用或 API key 无效")

        citations = data.get("data", [])
        results = []
        for c in citations:
            paper = c.get("citingPaper", {})
            if paper and paper.get("paperId"):
                results.append(self._normalize_paper(paper))
        return results

    async def get_references(
        self, paper_id: str, limit: int = 100, offset: int = 0,
        fields: str = _CITATION_FIELDS,
    ) -> List[Dict[str, Any]]:
        """获取该论文引用的论文列表（我引用了谁）"""
        pid = self._normalize_paper_id(paper_id)
        url = f"{self.base_url}/paper/{pid}/references"
        params = {
            "limit": min(limit, 1000),
            "offset": offset,
            "fields": fields,
        }

        data = await self.get(url, params=params, headers=self._default_headers())
        if data is None:
            raise APIRequestError("semanticscholar", 0, "参考文献数据请求失败，可能是 API 不可用或 API key 无效")

        references = data.get("data", [])
        results = []
        for r in references:
            paper = r.get("citedPaper", {})
            if paper and paper.get("paperId"):
                results.append(self._normalize_paper(paper))
        return results

    async def get_recommendations(
        self, paper_id: str, limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """获取 S2 推荐的相似论文"""
        pid = self._normalize_paper_id(paper_id)
        url = f"{self.base_url}/paper/forpaper/{pid}"
        params = {
            "limit": min(limit, 100),
            "fields": _DEFAULT_FIELDS,
        }

        data = await self.get(url, params=params, headers=self._default_headers())
        if data is None:
            raise APIRequestError("semanticscholar", 0, "推荐论文请求失败，可能是 API 不可用或 API key 无效")

        papers = data.get("data", [])
        return [self._normalize_paper(p) for p in papers if p.get("paperId")]

    async def get_tldr(self, paper_id: str) -> Optional[str]:
        """获取 AI 生成的一句话摘要"""
        paper = await self.get_paper(paper_id, fields="tldr")
        if paper and paper.get("tldr"):
            return paper["tldr"]
        return None

    async def batch_get_papers(
        self, paper_ids: List[str], fields: str = _DEFAULT_FIELDS,
    ) -> List[Dict[str, Any]]:
        """批量获取论文信息（最多 500 篇）"""
        url = f"{self.base_url}/paper/batch"
        body = {"ids": [self._normalize_paper_id(pid) for pid in paper_ids[:500]]}
        params = {"fields": fields}

        data = await self.post(
            url, json_body=body, headers=self._default_headers(),
        )
        if not data:
            return []

        # batch API 返回的是列表，可能含 None
        results = []
        for p in (data if isinstance(data, list) else data.get("data", [])):
            if p and p.get("paperId"):
                results.append(self._normalize_paper(p))
        return results

    def _normalize_paper(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        """标准化 S2 论文数据为统一格式"""
        external_ids = raw.get("externalIds") or {}

        oa_pdf = raw.get("openAccessPdf") or {}
        tldr_obj = raw.get("tldr") or {}

        return {
            "s2_id": raw.get("paperId", ""),
            "title": raw.get("title", ""),
            "abstract": raw.get("abstract", "") or "",
            "url": raw.get("url", "") or f"https://www.semanticscholar.org/paper/{raw.get('paperId', '')}",
            "year": raw.get("year"),
            "citation_count": raw.get("citationCount", 0) or 0,
            "reference_count": raw.get("referenceCount", 0) or 0,
            "fields_of_study": raw.get("fieldsOfStudy") or [],
            "venue": raw.get("venue", "") or "",
            "tldr": tldr_obj.get("text", "") if isinstance(tldr_obj, dict) else "",
            "doi": external_ids.get("DOI", "") or "",
            "arxiv_id": external_ids.get("ArXiv", "") or "",
            "openalex_id": "",  # S2 不返回 OpenAlex ID
            "oa_pdf_url": oa_pdf.get("url", "") if isinstance(oa_pdf, dict) else "",
            "source": "semanticscholar",
        }


# 全局单例（延迟初始化，因为需要 config 中的 api_key）
_s2_client: Optional[SemanticScholarClient] = None


def get_s2_client() -> SemanticScholarClient:
    """获取 S2 客户端单例"""
    global _s2_client
    if _s2_client is None:
        try:
            from arh.core.config import get_config
            config = get_config()
            api_key = config.crawler.semantic_scholar_api_key
        except Exception:
            api_key = ""
        _s2_client = SemanticScholarClient(api_key=api_key)
    return _s2_client
