"""
Crawler触发tool

允许 LLM 触发数据爬取task。
自动process源namemap（如 github → github_trending）。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

# 源namemap：用户/LLM 使用'sname → Crawler实际注册's source_name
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

_STATIC_DESC = "Trigger data crawling task. Can specify platform (arxiv/github/huggingface/openreview/semanticscholar/openalex/pwc/dblp/ccf) for data collection. Use when user needs to get latest data or update database."


class CrawlTool(BaseTool):
    concurrency_class = "exclusive"

    """Crawler触发tool

    触发指定平台's数据爬取task。
    自动map源nametoCrawler注册名。
    """

    @property
    def name(self) -> str:
        return "crawl"

    def get_description(self, context=None) -> str:
        """dynamicdescription：根据ed注册Crawlergenerate"""
        try:
            from arh.crawler.scheduler import crawl_scheduler
            available = list(crawl_scheduler._crawlers.keys())
            if available:
                platforms = ", ".join(available)
                return f"触发数据爬取task。when前可用平台: {platforms}。when用户需要get最新数据orupdatedatabase时使用。"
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
                    "description": "Crawl platforms: arxiv, github, huggingface, openreview, semanticscholar, openalex, pwc, dblp, ccf",
                    "enum": ["arxiv", "github", "huggingface", "openreview", "semanticscholar", "openalex", "pwc", "dblp", "ccf"],
                },
                "keyword": {
                    "type": "string",
                    "description": "Crawl keywords (optional)",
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
        source = self._require_str(kwargs, "source", "source")
        keyword = self._optional_str(kwargs, "keyword")

        try:
            from arh.crawler.scheduler import crawl_scheduler

            # map源name
            actual_source = SOURCE_NAME_MAP.get(source, source)

            # checkCrawlerisnoted注册
            if actual_source not in crawl_scheduler._crawlers:
                available = list(crawl_scheduler._crawlers.keys())
                return ToolResult.not_found_error(
                    f"Crawler '{source}' 未注册。可用Crawler: {', '.join(available)}"
                )

            # if指定关key词，临时settoCrawler上
            crawler = crawl_scheduler._crawlers[actual_source]
            original_keywords = crawler.keywords
            if keyword:
                crawler.keywords = [keyword]

            try:
                results = await crawl_scheduler.crawl_one(actual_source)
            finally:
                # resume原始关key词
                crawler.keywords = original_keywords

            count = len(results) if results else 0

            # format化结果
            result_details = []
            if results:
                for r in results[:5]:
                    result_details.append(f"  - {r.title} ({r.url})")

            output_parts = [f"ed触发 {source} 爬取task，get {count} 条结果"]
            if keyword:
                output_parts[0] += f"（关key词: {keyword}）"
            if result_details:
                output_parts.append("\n".join(result_details))

            return ToolResult.ok(
                output="\n".join(output_parts),
                data={"source": source, "count": count, "keyword": keyword},
            )
        except Exception as e:
            logger.error(f"Crawlertoolexecutefailed: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))
