"""
参考文献findtool — find指定论文引用's论文columntable

使用 Semantic Scholar API 's references 端点。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "Find all references cited by a paper.\n"
    "Input the paper's Arxiv ID, DOI or Semantic Scholar URL, returns the reference list of that paper.\n"
    "Use this tool when user wants to know 'what papers does this paper cite' or 'what is the theoretical foundation of this paper'.\n"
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
                    "description": "Paper identifier, supports Arxiv ID (e.g. 2604.20795), DOI, S2 URL, Arxiv URL",
                },
                "limit": {
                    "type": "integer",
                    "description": "Number of results to return, default 10, max 50",
                },
            },
            "required": ["paper_id"],
        }

    def get_timeout(self) -> float:
        return 30.0

    def get_display_summary(self) -> str:
        return "find参考文献"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        paper_id = self._require_str(kwargs, "paper_id", "paper_id")
        limit = self._optional_int(kwargs, "limit", default=10, min_val=1, max_val=50)

        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()
        except ImportError:
            return ToolResult.internal_error("semanticscholar 包未安装，请run: pip install semanticscholar")

        # 智能parse paper_id：title → S2 ID
        resolved_id = await self._resolve_paper_id(paper_id, s2)
        if not resolved_id:
            return ToolResult.ok(f"无法parse论文「{paper_id}」，请使用 Arxiv ID、DOI or S2 URL。")

        try:
            references = await s2.get_references(resolved_id, limit=limit)
        except Exception as e:
            from arh.research.api_client import APIRequestError
            if isinstance(e, APIRequestError):
                return ToolResult.internal_error(
                    f"Semantic Scholar API requestfailed: {e.message}。"
                    f"请check config.yaml 中's semantic_scholar_api_key config，or稍后retry。"
                )
            logger.error(f"参考文献findfailed: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))

        if not references:
            return ToolResult.ok(f"未找to该论文's参考文献。可能is论文 ID 无效。")

        formatted = []
        for i, r in enumerate(references, 1):
            entry = {
                "index": i,
                "title": r.get("title", "无title"),
                "url": r.get("url", ""),
                "year": r.get("year"),
                "citation_count": r.get("citation_count", 0),
                "venue": r.get("venue", ""),
                "s2_id": r.get("s2_id", ""),
            }
            formatted.append(entry)

        return ToolResult.ok(
            output=f"该论文引用 {len(references)} 篇参考文献",
            data={"paper_id": paper_id, "count": len(references), "references": formatted},
        )

    @staticmethod
    async def _resolve_paper_id(paper_id: str, s2_client) -> str:
        """智能parse paper_id：title→S2 ID"""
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
