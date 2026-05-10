"""
相似论文查找工具 — 使用 Semantic Scholar 推荐引擎查找相似论文

使用 S2 Recommendations API。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "查找与指定论文相似的相关论文。"
    "输入论文的 Arxiv ID、DOI 或 Semantic Scholar URL，返回 S2 推荐的相似论文。"
    "当用户想「找更多类似的论文」「扩展阅读范围」时使用此工具。"
)


class FindSimilarTool(BaseTool):
    concurrency_class = "parallel_safe"

    @property
    def name(self) -> str:
        return "find_similar"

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
                    "description": "返回结果数量，默认5，最大20",
                },
            },
            "required": ["paper_id"],
        }

    def get_timeout(self) -> float:
        return 30.0

    def get_display_summary(self) -> str:
        return "查找相似论文"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        paper_id = self._require_str(kwargs, "paper_id", "论文标识符")
        limit = self._optional_int(kwargs, "limit", default=5, min_val=1, max_val=20)

        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()
        except ImportError:
            return ToolResult.internal_error("semanticscholar 包未安装，请运行: pip install semanticscholar")

        try:
            # 先获取原论文信息
            source_paper = await s2.get_paper(paper_id, fields="paperId,title,year,citationCount")
            source_title = source_paper.get("title", "") if source_paper else paper_id

            similar = await s2.get_recommendations(paper_id, limit=limit)
            if not similar:
                return ToolResult.ok(f"未找到与「{source_title}」相似的论文。")

            formatted = []
            for i, s in enumerate(similar, 1):
                entry = {
                    "index": i,
                    "title": s.get("title", "无标题"),
                    "url": s.get("url", ""),
                    "year": s.get("year"),
                    "citation_count": s.get("citation_count", 0),
                    "venue": s.get("venue", ""),
                    "tldr": s.get("tldr", ""),
                    "s2_id": s.get("s2_id", ""),
                }
                formatted.append(entry)

            return ToolResult.ok(
                output=f"找到 {len(similar)} 篇与「{source_title}」相似的论文",
                data={"paper_id": paper_id, "source_title": source_title, "count": len(similar), "similar": formatted},
            )
        except Exception as e:
            logger.error(f"相似论文查找失败: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))
