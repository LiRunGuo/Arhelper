"""
论文搜索工具

调用 Recommender 进行论文搜索，支持关键词和领域筛选。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = "搜索学术论文。支持按关键词搜索，返回论文标题、作者、摘要、链接等信息。当用户需要查找论文时使用此工具。"


class SearchTool(BaseTool):
    concurrency_class = "parallel_safe"

    """论文搜索工具

    在本地数据库和 Arxiv 实时搜索论文。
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
            },
            "required": ["query"],
        }

    def get_timeout(self) -> float:
        return 30.0

    def get_display_summary(self) -> str:
        return "搜索 Arxiv 论文"

    async def execute(self, **kwargs) -> ToolResult:
        query = self._require_str(kwargs, "query", "搜索关键词")
        field = self._optional_str(kwargs, "field")
        limit = self._optional_int(kwargs, "limit", default=5, min_val=1, max_val=20)

        try:
            from arh.research.recommender import recommender
            results = await recommender.recommend_papers(
                query=query, field=field, limit=limit
            )
            if not results:
                return ToolResult.ok(f"未找到与「{query}」相关的论文。建议尝试更具体的英文关键词。")

            # 格式化结果
            formatted = []
            for i, r in enumerate(results, 1):
                abstract = r.get("abstract", "")
                entry = {
                    "index": i,
                    "title": r.get("title", "无标题"),
                    "url": r.get("url", ""),
                    "authors": r.get("authors", []),
                    "published": r.get("published", ""),
                    "abstract": (abstract[:300] + "...") if len(abstract) > 300 else abstract,
                    "source": r.get("source", ""),
                }
                formatted.append(entry)

            return ToolResult.ok(
                output=f"搜索「{query}」找到 {len(results)} 篇论文",
                data={"query": query, "count": len(results), "papers": formatted},
            )
        except Exception as e:
            logger.error(f"论文搜索工具执行失败: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))
