"""
引用查找工具 — 查找引用指定论文的论文列表

使用 Semantic Scholar API 的 citations 端点。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "查找引用了某篇论文的所有论文。"
    "输入论文的 Arxiv ID、DOI 或 Semantic Scholar URL，返回引用该论文的论文列表。"
    "当用户想知道「谁引用了这篇论文」「这篇论文的影响力如何」时使用此工具。"
)


class FindCitationsTool(BaseTool):
    concurrency_class = "parallel_safe"

    @property
    def name(self) -> str:
        return "find_citations"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "paper_id": {
                    "type": "string",
                    "description": "论文标识符，支持 Arxiv ID (如 2604.20795)、DOI、S2 URL、Arxiv URL",
                },
                "limit": {
                    "type": "integer",
                    "description": "返回结果数量，默认10，最大50",
                },
            },
            "required": ["paper_id"],
        }

    def get_timeout(self) -> float:
        return 30.0

    def get_display_summary(self) -> str:
        return "查找引用论文"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        paper_id = self._require_str(kwargs, "paper_id", "论文标识符")
        limit = self._optional_int(kwargs, "limit", default=10, min_val=1, max_val=50)

        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()
        except ImportError:
            return ToolResult.internal_error("semanticscholar 包未安装，请运行: pip install semanticscholar")

        try:
            citations = await s2.get_citations(paper_id, limit=limit)
            if not citations:
                return ToolResult.ok(f"未找到引用该论文的论文。可能是论文 ID 无效或该论文尚未被引用。")

            formatted = []
            for i, c in enumerate(citations, 1):
                entry = {
                    "index": i,
                    "title": c.get("title", "无标题"),
                    "url": c.get("url", ""),
                    "year": c.get("year"),
                    "citation_count": c.get("citation_count", 0),
                    "venue": c.get("venue", ""),
                    "s2_id": c.get("s2_id", ""),
                }
                formatted.append(entry)

            return ToolResult.ok(
                output=f"找到 {len(citations)} 篇引用该论文的论文",
                data={"paper_id": paper_id, "count": len(citations), "citations": formatted},
            )
        except Exception as e:
            logger.error(f"引用查找失败: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))
