"""
论文searchtool

多源search：本地 DB → Arxiv → Semantic Scholar → OpenAlex
support backend parameter指定search后端。
"""

from typing import Any, Dict, List

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "Search academic papers. Supports multi-source search (Arxiv/Semantic Scholar/OpenAlex), returns paper title, authors, abstract, citation count, links, etc.\n"
    "Use this tool when user needs to find papers.\n"
)


class SearchTool(BaseTool):
    concurrency_class = "parallel_safe"

    """论文searchtool

    多源search：本地 DB → Arxiv → Semantic Scholar → OpenAlex（按可用性回退）
    """

    @property
    def name(self) -> str:
        return "search_paper"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search keywords, can be English terms or Chinese description",
                },
                "field": {
                    "type": "string",
                    "description": "Subfield filter (optional), e.g. NLP, CV, reinforcement learning",
                },
                "limit": {
                    "type": "integer",
                    "description": "Number of results to return, default 5",
                },
                "backend": {
                    "type": "string",
                    "description": "Search backend: arxiv (default), semanticscholar, openalex, all (multi-source merge)",
                    "enum": ["arxiv", "semanticscholar", "openalex", "all"],
                },
            },
            "required": ["query"],
        }

    def get_timeout(self) -> float:
        return 45.0

    def get_display_summary(self) -> str:
        return "search学术论文"

    async def execute(self, **kwargs) -> ToolResult:
        query = self._require_str(kwargs, "query", "search关key词")
        field = self._optional_str(kwargs, "field")
        limit = self._optional_int(kwargs, "limit", default=5, min_val=1, max_val=20)
        backend = self._optional_str(kwargs, "backend") or "arxiv"

        # 中文关key词自动翻译
        try:
            from arh.research.keyword_translator import translate_chinese_keywords
            enriched_query = translate_chinese_keywords(query)
        except Exception:
            enriched_query = query

        # 尝试使用 SearchOrchestrator（if已initialization）
        try:
            from arh.research.search_orchestrator import search_orchestrator
            if search_orchestrator.available_backends:
                backends = None if backend == "all" else [backend]
                strategy = "merge" if backend == "all" else "fallback"
                hits = await search_orchestrator.search(
                    query=enriched_query, backends=backends, limit=limit,
                    strategy=strategy, field=field,
                )
                if hits:
                    formatted = [self._hit_to_dict(i, h) for i, h in enumerate(hits, 1)]
                    sources = set(h.backend for h in hits)
                    return ToolResult.ok(
                        output=f"search「{query}」找to {len(hits)} 篇论文 (来源: {', '.join(sources)})",
                        data={"query": query, "count": len(hits), "backend": backend, "papers": formatted},
                    )
        except Exception:
            pass  # 回退to旧逻辑

        # 回退：直接call各后端
        all_results = []

        if backend in ("arxiv", "all"):
            results = await self._search_arxiv(query, field, limit)
            all_results.extend(results)

        if backend in ("semanticscholar", "all") and len(all_results) < limit:
            results = await self._search_s2(enriched_query, limit - len(all_results))
            all_results.extend(results)

        if backend in ("openalex", "all") and len(all_results) < limit:
            results = await self._search_openalex(enriched_query, limit - len(all_results))
            all_results.extend(results)

        # 去重（按title相似度）
        all_results = self._deduplicate(all_results)
        all_results = all_results[:limit]

        if not all_results:
            return ToolResult.ok(f"未找towith「{query}」相关's论文。建议尝试更具体's英文关key词。")

        # format化结果
        formatted = []
        for i, r in enumerate(all_results, 1):
            abstract = r.get("abstract", "")
            entry = {
                "index": i,
                "title": r.get("title", "无title"),
                "url": r.get("url", ""),
                "authors": r.get("authors", []),
                "published": r.get("published", "") or str(r.get("year", "")),
                "abstract": (abstract[:300] + "...") if len(abstract) > 300 else abstract,
                "source": r.get("source", ""),
                "citation_count": r.get("citation_count", 0),
                "tldr": r.get("tldr", ""),
            }
            formatted.append(entry)

        sources = set(r.get("source", "") for r in all_results)
        return ToolResult.ok(
            output=f"search「{query}」找to {len(all_results)} 篇论文 (来源: {', '.join(sources)})",
            data={"query": query, "count": len(all_results), "backend": backend, "papers": formatted},
        )

    @staticmethod
    def _hit_to_dict(index: int, hit) -> Dict[str, Any]:
        """将 SearchHit 转为outputdict"""
        from arh.research.search_backend import SearchHit
        if isinstance(hit, SearchHit):
            abstract = hit.abstract
            return {
                "index": index,
                "title": hit.title,
                "url": hit.url,
                "authors": hit.authors,
                "published": hit.published or str(hit.year or ""),
                "abstract": (abstract[:300] + "...") if len(abstract) > 300 else abstract,
                "source": hit.source,
                "citation_count": hit.citation_count,
                "tldr": hit.tldr,
                "doi": hit.doi,
                "venue": hit.venue,
            }
        # 兼容 dict input
        abstract = hit.get("abstract", "")
        return {
            "index": index,
            "title": hit.get("title", ""),
            "url": hit.get("url", ""),
            "authors": hit.get("authors", []),
            "published": hit.get("published", "") or str(hit.get("year", "")),
            "abstract": (abstract[:300] + "...") if len(abstract) > 300 else abstract,
            "source": hit.get("source", ""),
            "citation_count": hit.get("citation_count", 0),
            "tldr": hit.get("tldr", ""),
        }

    async def _search_arxiv(self, query: str, field: str, limit: int) -> List[Dict]:
        """通ed Recommender（Arxiv）search"""
        try:
            from arh.research.recommender import recommender
            return await recommender.recommend_papers(query=query, field=field, limit=limit)
        except Exception as e:
            logger.debug(f"Arxiv searchfailed: {e}")
            return []

    async def _search_s2(self, query: str, limit: int) -> List[Dict]:
        """通ed Semantic Scholar search"""
        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()
            papers = await s2.search(query=query, limit=limit)
            # S2 结果已经is标准format，add source 标记
            for p in papers:
                p["source"] = "semanticscholar"
            return papers
        except ImportError:
            logger.debug("semanticscholar 包未安装，S2 searchnot可用")
            return []
        except Exception as e:
            logger.debug(f"S2 searchfailed: {e}")
            return []

    async def _search_openalex(self, query: str, limit: int) -> List[Dict]:
        """通ed OpenAlex search（Phase 2 实现）"""
        try:
            from arh.research.openalex_client import get_openalex_client
            oa = get_openalex_client()
            papers = await oa.search_works(query=query, limit=limit)
            for p in papers:
                p["source"] = "openalex"
            return papers
        except ImportError:
            logger.debug("pyalex 包未安装，OpenAlex searchnot可用")
            return []
        except Exception as e:
            logger.debug(f"OpenAlex searchfailed: {e}")
            return []

    @staticmethod
    def _deduplicate(results: List[Dict]) -> List[Dict]:
        """按title去重（简单前缀匹配）"""
        seen_titles = set()
        unique = []
        for r in results:
            title = r.get("title", "").lower().strip()
            # 取title前 50 字符作为去重 key
            key = title[:50] if len(title) >= 50 else title
            if key not in seen_titles:
                seen_titles.add(key)
                unique.append(r)
        return unique
