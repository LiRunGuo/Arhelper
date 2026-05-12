"""
find论文代码实现with基准测试tool

使用 PapersWithCode API find论文's开源代码实现and基准测试结果。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "Find paper's open-source code implementation and benchmark results."
    "Input paper ID or title, return related GitHub repositories, star counts, frameworks, and benchmark rankings."
    "Use this tool when user wants to know 'Does this paper have open-source code?' or 'What is the SOTA for a certain task?'"
)


class FindCodeTool(BaseTool):
    concurrency_class = "parallel_safe"

    @property
    def name(self) -> str:
        return "find_code"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "paper_id": {
                    "type": "string",
                    "description": "Paper identifier, supports Arxiv ID (e.g. 2106.14840v1), DOI or paper title",
                },
                "type": {
                    "type": "string",
                    "description": "Query type: code (code only), benchmark (benchmarks only), both (both, default)",
                    "enum": ["code", "benchmark", "both"],
                },
                "limit": {
                    "type": "integer",
                    "description": "Number of results to return, default 5",
                },
            },
            "required": ["paper_id"],
        }

    def get_timeout(self) -> float:
        return 45.0

    def get_display_summary(self) -> str:
        return "find论文代码and基准测试"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        paper_id = self._require_str(kwargs, "paper_id", "paper_id")
        query_type = self._optional_str(kwargs, "type") or "both"
        limit = self._optional_int(kwargs, "limit", default=5, min_val=1, max_val=20)

        try:
            from arh.research.pwc_client import get_pwc_client
            pwc = get_pwc_client()
        except ImportError:
            return ToolResult.internal_error("httpx 未安装，PapersWithCode 客户端not可用")

        # PWC API 's paper_id notis Arxiv ID，而is内部 slug，
        # 所以直接用 arxiv ID 调 get_paper 会 404。策略：先search再get。
        paper = None
        code_results = []
        benchmark_results = []

        # from Arxiv ID 提取title关key词用于search
        import re
        search_query = paper_id
        # ifis纯 arxiv ID，通ed S2 gettitle后再搜 PWC
        if re.match(r'\d{4}\.\d{4,5}(?:v\d+)?$', paper_id.strip()):
            try:
                from arh.research.s2_client import get_s2_client
                s2 = get_s2_client()
                s2_paper = await s2.get_paper(f"ARXIV:{paper_id}", fields="title")
                if s2_paper and s2_paper.get("title"):
                    search_query = s2_paper["title"]
            except Exception:
                pass

        # search论文（PWC 使用titlesearch，notis ID）
        try:
            search_results = await pwc.search(query=search_query, limit=1)
            if search_results:
                paper = search_results[0]
        except Exception as e:
            logger.debug(f"PWC searchfailed: {e}")

        if not paper:
            return ToolResult.ok(f"未找to论文「{paper_id}」's相关代码or基准测试。")

        actual_id = paper.get("paper_id", "")
        paper_title = paper.get("title", paper_id)

        # get代码仓库
        if query_type in ("code", "both") and actual_id:
            try:
                code_results = await pwc.get_paper_code(actual_id)
                code_results = code_results[:limit]
            except Exception as e:
                logger.debug(f"get代码仓库failed: {e}")

        # get基准测试
        if query_type in ("benchmark", "both") and actual_id:
            try:
                benchmark_results = await pwc.get_paper_benchmarks(actual_id)
                benchmark_results = benchmark_results[:limit]
            except Exception as e:
                logger.debug(f"get基准测试failed: {e}")

        # format化结果
        formatted_code = []
        for i, repo in enumerate(code_results, 1):
            formatted_code.append({
                "index": i,
                "name": repo.get("name", ""),
                "url": repo.get("url", ""),
                "stars": repo.get("stars", 0),
                "framework": repo.get("framework", ""),
                "is_official": repo.get("is_official", False),
            })

        formatted_benchmarks = []
        for i, bm in enumerate(benchmark_results, 1):
            formatted_benchmarks.append({
                "index": i,
                "name": bm.get("name", ""),
                "dataset": bm.get("dataset", ""),
                "metric": bm.get("metric", ""),
                "task": bm.get("task", ""),
                "value": bm.get("value"),
            })

        if not formatted_code and not formatted_benchmarks:
            return ToolResult.ok(
                f"论文「{paper_title}」暂无开源代码or基准测试记录。"
            )

        parts = []
        if formatted_code:
            parts.append(f"{len(formatted_code)} 个代码仓库")
        if formatted_benchmarks:
            parts.append(f"{len(formatted_benchmarks)} 个基准测试")

        return ToolResult.ok(
            output=f"论文「{paper_title}」: {', '.join(parts)}",
            data={
                "paper_title": paper_title,
                "paper_id": actual_id,
                "repositories": formatted_code,
                "benchmarks": formatted_benchmarks,
            },
        )
