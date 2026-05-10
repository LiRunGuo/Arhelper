"""
论文搜索工具

多源搜索：本地 DB → Arxiv → Semantic Scholar → OpenAlex
支持 backend 参数指定搜索后端。
"""

from typing import Any, Dict, List

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "搜索学术论文。支持多源搜索（Arxiv/Semantic Scholar/OpenAlex），返回论文标题、作者、摘要、引用数、链接等信息。"
    "当用户需要查找论文时使用此工具。"
)


class SearchTool(BaseTool):
    concurrency_class = "parallel_safe"

    """论文搜索工具

    多源搜索：本地 DB → Arxiv → Semantic Scholar → OpenAlex（按可用性回退）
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
                    "description": "搜索关键词，可以是英文术语或中文描述",
                },
                "field": {
                    "type": "string",
                    "description": "细分领域筛选（可选），如 NLP、CV、强化学习",
                },
                "limit": {
                    "type": "integer",
                    "description": "返回结果数量，默认5",
                },
                "backend": {
                    "type": "string",
                    "description": "搜索后端: arxiv(默认), semanticscholar, openalex, all(多源合并)",
                    "enum": ["arxiv", "semanticscholar", "openalex", "all"],
                },
            },
            "required": ["query"],
        }

    def get_timeout(self) -> float:
        return 45.0

    def get_display_summary(self) -> str:
        return "搜索学术论文"

    async def execute(self, **kwargs) -> ToolResult:
        query = self._require_str(kwargs, "query", "搜索关键词")
        field = self._optional_str(kwargs, "field")
        limit = self._optional_int(kwargs, "limit", default=5, min_val=1, max_val=20)
        backend = self._optional_str(kwargs, "backend") or "arxiv"

        # 中文关键词自动翻译
        try:
            from arh.research.keyword_translator import translate_chinese_keywords
            enriched_query = translate_chinese_keywords(query)
        except Exception:
            enriched_query = query

        # 尝试使用 SearchOrchestrator（如果已初始化）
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
                        output=f"搜索「{query}」找到 {len(hits)} 篇论文 (来源: {', '.join(sources)})",
                        data={"query": query, "count": len(hits), "backend": backend, "papers": formatted},
                    )
        except Exception:
            pass  # 回退到旧逻辑

        # 回退：直接调用各后端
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

        # 去重（按标题相似度）
        all_results = self._deduplicate(all_results)
        all_results = all_results[:limit]

        if not all_results:
            return ToolResult.ok(f"未找到与「{query}」相关的论文。建议尝试更具体的英文关键词。")

        # 格式化结果
        formatted = []
        for i, r in enumerate(all_results, 1):
            abstract = r.get("abstract", "")
            entry = {
                "index": i,
                "title": r.get("title", "无标题"),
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
            output=f"搜索「{query}」找到 {len(all_results)} 篇论文 (来源: {', '.join(sources)})",
            data={"query": query, "count": len(all_results), "backend": backend, "papers": formatted},
        )

    @staticmethod
    def _hit_to_dict(index: int, hit) -> Dict[str, Any]:
        """将 SearchHit 转为输出字典"""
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
        # 兼容 dict 输入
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
        """通过 Recommender（Arxiv）搜索"""
        try:
            from arh.research.recommender import recommender
            return await recommender.recommend_papers(query=query, field=field, limit=limit)
        except Exception as e:
            logger.debug(f"Arxiv 搜索失败: {e}")
            return []

    async def _search_s2(self, query: str, limit: int) -> List[Dict]:
        """通过 Semantic Scholar 搜索"""
        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()
            papers = await s2.search(query=query, limit=limit)
            # S2 结果已经是标准格式，添加 source 标记
            for p in papers:
                p["source"] = "semanticscholar"
            return papers
        except ImportError:
            logger.debug("semanticscholar 包未安装，S2 搜索不可用")
            return []
        except Exception as e:
            logger.debug(f"S2 搜索失败: {e}")
            return []

    async def _search_openalex(self, query: str, limit: int) -> List[Dict]:
        """通过 OpenAlex 搜索（Phase 2 实现）"""
        try:
            from arh.research.openalex_client import get_openalex_client
            oa = get_openalex_client()
            papers = await oa.search_works(query=query, limit=limit)
            for p in papers:
                p["source"] = "openalex"
            return papers
        except ImportError:
            logger.debug("pyalex 包未安装，OpenAlex 搜索不可用")
            return []
        except Exception as e:
            logger.debug(f"OpenAlex 搜索失败: {e}")
            return []

    @staticmethod
    def _deduplicate(results: List[Dict]) -> List[Dict]:
        """按标题去重（简单前缀匹配）"""
        seen_titles = set()
        unique = []
        for r in results:
            title = r.get("title", "").lower().strip()
            # 取标题前 50 字符作为去重 key
            key = title[:50] if len(title) >= 50 else title
            if key not in seen_titles:
                seen_titles.add(key)
                unique.append(r)
        return unique
