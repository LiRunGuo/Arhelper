"""
搜索后端抽象 + 标准化结果

定义 SearchBackend 接口和 SearchHit 标准化结果，
使所有搜索源（Arxiv, S2, OpenAlex, DBLP, 本地 DB）统一输出。
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class SearchHit:
    """标准化搜索结果"""
    title: str
    url: str
    abstract: str = ""
    authors: List[str] = field(default_factory=list)
    published: str = ""
    year: Optional[int] = None
    doi: str = ""
    citation_count: int = 0
    reference_count: int = 0
    venue: str = ""
    tldr: str = ""
    oa_status: str = ""
    oa_pdf_url: str = ""
    fields_of_study: List[str] = field(default_factory=list)
    source: str = ""
    backend: str = ""
    score: float = 0.0
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """转为字典（用于 ToolResult.data）"""
        return {
            "title": self.title,
            "url": self.url,
            "abstract": self.abstract,
            "authors": self.authors,
            "published": self.published or str(self.year or ""),
            "doi": self.doi,
            "citation_count": self.citation_count,
            "venue": self.venue,
            "tldr": self.tldr,
            "oa_status": self.oa_status,
            "oa_pdf_url": self.oa_pdf_url,
            "fields_of_study": self.fields_of_study,
            "source": self.source,
            "backend": self.backend,
        }


class SearchBackend(ABC):
    """搜索后端抽象基类"""

    name: str = ""

    @abstractmethod
    async def search(self, query: str, limit: int = 10, **filters) -> List[SearchHit]:
        """执行搜索"""
        ...

    def supports(self, capability: str) -> bool:
        """查询后端是否支持某种能力

        capabilities: "citations", "semantic", "fulltext", "deadlines", "code"
        """
        return False

    @property
    def priority(self) -> int:
        """搜索优先级（越小越优先）"""
        return 100


class ArxivSearchBackend(SearchBackend):
    """Arxiv 搜索后端"""

    name = "arxiv"

    async def search(self, query: str, limit: int = 10, **filters) -> List[SearchHit]:
        try:
            from arh.research.recommender import recommender
            results = await recommender.recommend_papers(query=query, limit=limit)
            hits = []
            for r in results:
                hits.append(SearchHit(
                    title=r.get("title", ""),
                    url=r.get("url", ""),
                    abstract=r.get("abstract", ""),
                    authors=r.get("authors", []),
                    published=r.get("published", ""),
                    source="arxiv",
                    backend="arxiv",
                ))
            return hits
        except Exception:
            return []

    def supports(self, capability: str) -> bool:
        return capability in ("fulltext",)

    @property
    def priority(self) -> int:
        return 10


class S2SearchBackend(SearchBackend):
    """Semantic Scholar 搜索后端"""

    name = "semanticscholar"

    async def search(self, query: str, limit: int = 10, **filters) -> List[SearchHit]:
        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()
            year = filters.get("year", "")
            papers = await s2.search(query=query, limit=limit, year=year)
            hits = []
            for p in papers:
                hits.append(SearchHit(
                    title=p.get("title", ""),
                    url=p.get("url", ""),
                    abstract=p.get("abstract", ""),
                    year=p.get("year"),
                    doi=p.get("doi", ""),
                    citation_count=p.get("citation_count", 0),
                    reference_count=p.get("reference_count", 0),
                    venue=p.get("venue", ""),
                    tldr=p.get("tldr", ""),
                    fields_of_study=p.get("fields_of_study", []),
                    oa_pdf_url=p.get("oa_pdf_url", ""),
                    source="semanticscholar",
                    backend="semanticscholar",
                ))
            return hits
        except ImportError:
            return []
        except Exception:
            return []

    def supports(self, capability: str) -> bool:
        return capability in ("citations", "semantic", "references")

    @property
    def priority(self) -> int:
        return 20


class OpenAlexSearchBackend(SearchBackend):
    """OpenAlex 搜索后端"""

    name = "openalex"

    async def search(self, query: str, limit: int = 10, **filters) -> List[SearchHit]:
        try:
            from arh.research.openalex_client import get_openalex_client
            from arh.research.keyword_translator import translate_chinese_keywords
            oa = get_openalex_client()

            # OpenAlex 对中文支持差，先翻译为英文
            search_query = translate_chinese_keywords(query)
            # 提取翻译后的英文部分用于搜索
            import re
            english_terms = re.findall(r'[A-Za-z][A-Za-z0-9\- ]*[A-Za-z0-9]', search_query)
            if english_terms:
                search_query = " ".join(english_terms)

            oa_filters = {}
            if filters.get("year"):
                oa_filters["publication_year"] = str(filters["year"])
            works = await oa.search_works(query=search_query, limit=limit, filters=oa_filters if oa_filters else None)
            hits = []
            for w in works:
                hits.append(SearchHit(
                    title=w.get("title", ""),
                    url=w.get("url", ""),
                    abstract=w.get("abstract", ""),
                    authors=w.get("authors", []),
                    year=w.get("year"),
                    doi=w.get("doi", ""),
                    citation_count=w.get("citation_count", 0),
                    reference_count=w.get("reference_count", 0),
                    venue=w.get("venue", ""),
                    fields_of_study=w.get("fields_of_study", []),
                    oa_status=w.get("oa_status", ""),
                    oa_pdf_url=w.get("oa_pdf_url", ""),
                    source="openalex",
                    backend="openalex",
                ))
            return hits
        except ImportError:
            return []
        except Exception:
            return []

    def supports(self, capability: str) -> bool:
        return capability in ("semantic", "topics", "institutional")

    @property
    def priority(self) -> int:
        return 30


class DBLPSearchBackend(SearchBackend):
    """DBLP 搜索后端"""

    name = "dblp"

    async def search(self, query: str, limit: int = 10, **filters) -> List[SearchHit]:
        try:
            from arh.research.dblp_client import get_dblp_client
            dblp = get_dblp_client()
            results = await dblp.search(query=query, limit=limit)
            hits = []
            for r in results:
                hits.append(SearchHit(
                    title=r.get("title", ""),
                    url=r.get("url", ""),
                    authors=r.get("authors", []),
                    year=r.get("year"),
                    doi=r.get("doi", ""),
                    venue=r.get("venue", ""),
                    source="dblp",
                    backend="dblp",
                ))
            return hits
        except ImportError:
            return []
        except Exception:
            return []

    def supports(self, capability: str) -> bool:
        return capability in ("proceedings",)

    @property
    def priority(self) -> int:
        return 40


class LocalDBSearchBackend(SearchBackend):
    """本地数据库搜索后端"""

    name = "local_db"

    async def search(self, query: str, limit: int = 10, **filters) -> List[SearchHit]:
        try:
            from arh.research.recommender import recommender
            results = recommender._search_local_db(query, field=filters.get("field", ""), limit=limit)
            hits = []
            for r in results:
                hits.append(SearchHit(
                    title=r.get("title", ""),
                    url=r.get("url", ""),
                    abstract=r.get("abstract", ""),
                    authors=r.get("authors", []),
                    published=r.get("published", ""),
                    source=r.get("source", ""),
                    backend="local_db",
                ))
            return hits
        except Exception:
            return []

    def supports(self, capability: str) -> bool:
        return False

    @property
    def priority(self) -> int:
        return 0  # 本地 DB 最优先
