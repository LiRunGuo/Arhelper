"""
查找论文代码实现与基准测试工具

使用 PapersWithCode API 查找论文的开源代码实现和基准测试结果。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "查找论文的开源代码实现和基准测试结果。"
    "输入论文 ID 或标题，返回相关的 GitHub 仓库、星标数、框架以及基准测试排名。"
    "当用户想知道「这篇论文有开源代码吗」「某个任务的 SOTA 是什么」时使用此工具。"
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
                    "description": "论文标识符，支持 Arxiv ID (如 2106.14840v1)、DOI 或论文标题",
                },
                "type": {
                    "type": "string",
                    "description": "查询类型: code(仅代码), benchmark(仅基准测试), both(两者，默认)",
                    "enum": ["code", "benchmark", "both"],
                },
                "limit": {
                    "type": "integer",
                    "description": "返回结果数量，默认5",
                },
            },
            "required": ["paper_id"],
        }

    def get_timeout(self) -> float:
        return 45.0

    def get_display_summary(self) -> str:
        return "查找论文代码和基准测试"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        paper_id = self._require_str(kwargs, "paper_id", "论文标识符")
        query_type = self._optional_str(kwargs, "type") or "both"
        limit = self._optional_int(kwargs, "limit", default=5, min_val=1, max_val=20)

        try:
            from arh.research.pwc_client import get_pwc_client
            pwc = get_pwc_client()
        except ImportError:
            return ToolResult.internal_error("httpx 未安装，PapersWithCode 客户端不可用")

        # PWC API 的 paper_id 不是 Arxiv ID，而是内部 slug，
        # 所以直接用 arxiv ID 调 get_paper 会 404。策略：先搜索再获取。
        paper = None
        code_results = []
        benchmark_results = []

        # 从 Arxiv ID 提取标题关键词用于搜索
        import re
        search_query = paper_id
        # 如果是纯 arxiv ID，通过 S2 获取标题后再搜 PWC
        if re.match(r'\d{4}\.\d{4,5}(?:v\d+)?$', paper_id.strip()):
            try:
                from arh.research.s2_client import get_s2_client
                s2 = get_s2_client()
                s2_paper = await s2.get_paper(f"ARXIV:{paper_id}", fields="title")
                if s2_paper and s2_paper.get("title"):
                    search_query = s2_paper["title"]
            except Exception:
                pass

        # 搜索论文（PWC 使用标题搜索，不是 ID）
        try:
            search_results = await pwc.search(query=search_query, limit=1)
            if search_results:
                paper = search_results[0]
        except Exception as e:
            logger.debug(f"PWC 搜索失败: {e}")

        if not paper:
            return ToolResult.ok(f"未找到论文「{paper_id}」的相关代码或基准测试。")

        actual_id = paper.get("paper_id", "")
        paper_title = paper.get("title", paper_id)

        # 获取代码仓库
        if query_type in ("code", "both") and actual_id:
            try:
                code_results = await pwc.get_paper_code(actual_id)
                code_results = code_results[:limit]
            except Exception as e:
                logger.debug(f"获取代码仓库失败: {e}")

        # 获取基准测试
        if query_type in ("benchmark", "both") and actual_id:
            try:
                benchmark_results = await pwc.get_paper_benchmarks(actual_id)
                benchmark_results = benchmark_results[:limit]
            except Exception as e:
                logger.debug(f"获取基准测试失败: {e}")

        # 格式化结果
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
                f"论文「{paper_title}」暂无开源代码或基准测试记录。"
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
