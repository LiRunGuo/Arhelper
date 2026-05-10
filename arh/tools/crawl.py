"""
爬虫触发工具

允许 LLM 触发数据爬取任务。
自动处理源名称映射（如 github → github_trending）。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

# 源名称映射：用户/LLM 使用的名称 → 爬虫实际注册的 source_name
SOURCE_NAME_MAP = {
    "arxiv": "arxiv",
    "github": "github_trending",
    "huggingface": "huggingface",
    "openreview": "openreview",
    "semanticscholar": "semanticscholar",
    "s2": "semanticscholar",
    "openalex": "openalex",
    "pwc": "paperswithcode",
    "paperswithcode": "paperswithcode",
    "dblp": "dblp",
    "ccf": "ccf_deadlines",
}

_STATIC_DESC = "触发数据爬取任务。可指定平台（arxiv/github/huggingface/openreview/semanticscholar/openalex/pwc/dblp/ccf）进行数据采集。当用户需要获取最新数据或更新数据库时使用。"


class CrawlTool(BaseTool):
    concurrency_class = "exclusive"

    """爬虫触发工具

    触发指定平台的数据爬取任务。
    自动映射源名称到爬虫注册名。
    """

    @property
    def name(self) -> str:
        return "crawl"

    def get_description(self, context=None) -> str:
        """动态描述：根据已注册爬虫生成"""
        try:
            from arh.crawler.scheduler import crawl_scheduler
            available = list(crawl_scheduler._crawlers.keys())
            if available:
                platforms = ", ".join(available)
                return f"触发数据爬取任务。当前可用平台: {platforms}。当用户需要获取最新数据或更新数据库时使用。"
        except Exception:
            pass
        return _STATIC_DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "description": "爬取平台：arxiv, github, huggingface, openreview, semanticscholar, openalex, pwc, dblp, ccf",
                    "enum": ["arxiv", "github", "huggingface", "openreview", "semanticscholar", "openalex", "pwc", "dblp", "ccf"],
                },
                "keyword": {
                    "type": "string",
                    "description": "爬取关键词（可选）",
                },
            },
            "required": ["source"],
        }

    def is_read_only(self) -> bool:
        return False

    def requires_plan(self) -> bool:
        return True

    def get_timeout(self) -> float:
        return 120.0

    def get_display_summary(self) -> str:
        return "爬取平台数据"

    async def execute(self, **kwargs) -> ToolResult:
        source = self._require_str(kwargs, "source", "爬取平台")
        keyword = self._optional_str(kwargs, "keyword")

        try:
            from arh.crawler.scheduler import crawl_scheduler

            # 映射源名称
            actual_source = SOURCE_NAME_MAP.get(source, source)

            # 检查爬虫是否已注册
            if actual_source not in crawl_scheduler._crawlers:
                available = list(crawl_scheduler._crawlers.keys())
                return ToolResult.not_found_error(
                    f"爬虫 '{source}' 未注册。可用爬虫: {', '.join(available)}"
                )

            # 如果指定了关键词，临时设置到爬虫上
            crawler = crawl_scheduler._crawlers[actual_source]
            original_keywords = crawler.keywords
            if keyword:
                crawler.keywords = [keyword]

            try:
                results = await crawl_scheduler.crawl_one(actual_source)
            finally:
                # 恢复原始关键词
                crawler.keywords = original_keywords

            count = len(results) if results else 0

            # 格式化结果
            result_details = []
            if results:
                for r in results[:5]:
                    result_details.append(f"  - {r.title} ({r.url})")

            output_parts = [f"已触发 {source} 爬取任务，获取 {count} 条结果"]
            if keyword:
                output_parts[0] += f"（关键词: {keyword}）"
            if result_details:
                output_parts.append("\n".join(result_details))

            return ToolResult.ok(
                output="\n".join(output_parts),
                data={"source": source, "count": count, "keyword": keyword},
            )
        except Exception as e:
            logger.error(f"爬虫工具执行失败: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))
