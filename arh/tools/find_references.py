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

        # 智能解析 paper_id：标题 → S2 ID
        resolved_id = await self._resolve_paper_id(paper_id, s2)
        if not resolved_id:
            return ToolResult.ok(f"无法解析论文「{paper_id}」，请使用 Arxiv ID、DOI 或 S2 URL。")

        try:
            references = await s2.get_references(resolved_id, limit=limit)
        except Exception as e:
            from arh.research.api_client import APIRequestError
            if isinstance(e, APIRequestError):
                return ToolResult.internal_error(
                    f"Semantic Scholar API 请求失败: {e.message}。"
                    f"请检查 config.yaml 中的 semantic_scholar_api_key 配置，或稍后重试。"
                )
            logger.error(f"参考文献查找失败: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))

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

    @staticmethod
    async def _resolve_paper_id(paper_id: str, s2_client) -> str:
        """智能解析 paper_id：标题→S2 ID"""
        import re
        pid = paper_id.strip()
        if re.match(r'\d{4}\.\d{4,5}(?:v\d+)?$', pid):
            return f"ARXIV:{pid}"
        if pid.startswith("10.") and "/" in pid:
            return f"DOI:{pid}"
        if pid.startswith(("ARXIV:", "DOI:", "CorpusId:", "PMID:", "ACL:")):
            return pid
        if "semanticscholar.org/paper/" in pid:
            match = re.search(r'/paper/([a-f0-9]{40})', pid)
            if match:
                return match.group(1)
        if "arxiv.org" in pid:
            match = re.search(r'(\d{4}\.\d{4,5}(?:v\d+)?)', pid)
            if match:
                return f"ARXIV:{match.group(1)}"
        try:
            results = await s2_client.search(query=pid, limit=1)
            if results and results[0].get("s2_id"):
                return results[0]["s2_id"]
        except Exception:
            pass
        return paper_id
