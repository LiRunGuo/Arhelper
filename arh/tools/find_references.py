"""
参考文献查找工具 — 查找指定论文引用的论文列表

使用 Semantic Scholar API 的 references 端点。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "查找某篇论文引用的所有参考文献。"
    "输入论文的 Arxiv ID、DOI 或 Semantic Scholar URL，返回该论文引用的参考文献列表。"
    "当用户想知道「这篇论文引用了哪些论文」「这篇论文的理论基础是什么」时使用此工具。"
)


class FindReferencesTool(BaseTool):
    concurrency_class = "parallel_safe"

    @property
    def name(self) -> str:
        return "find_references"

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
        return "查找参考文献"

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
            references = await s2.get_references(paper_id, limit=limit)
            if not references:
                return ToolResult.ok(f"未找到该论文的参考文献。可能是论文 ID 无效。")

            formatted = []
            for i, r in enumerate(references, 1):
                entry = {
                    "index": i,
                    "title": r.get("title", "无标题"),
                    "url": r.get("url", ""),
                    "year": r.get("year"),
                    "citation_count": r.get("citation_count", 0),
                    "venue": r.get("venue", ""),
                    "s2_id": r.get("s2_id", ""),
                }
                formatted.append(entry)

            return ToolResult.ok(
                output=f"该论文引用了 {len(references)} 篇参考文献",
                data={"paper_id": paper_id, "count": len(references), "references": formatted},
            )
        except Exception as e:
            logger.error(f"参考文献查找失败: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))
