"""
网络searchtool

通ed DuckDuckGo search引擎get网络info。
supportsystem代理（http_proxy/https_proxy 环境变量）。
优先使用 ddgs 包（新版），回退to duckduckgo_search 包（旧版）。
"""

import os
from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)


def _get_proxy_url() -> str:
    """from环境变量get代理 URL"""
    return os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""


def _import_ddgs():
    """导入 DDGS，优先使用新版 ddgs 包"""
    try:
        from ddgs import DDGS
        return DDGS
    except ImportError:
        pass
    try:
        from duckduckgo_search import DDGS
        return DDGS
    except ImportError:
        return None


_DESC = "Search the internet for information. Use when user asks for real-time info, news, or needs to get materials from the internet."


class WebSearchTool(BaseTool):
    concurrency_class = "parallel_safe"

    """网络searchtool

    使用 DuckDuckGo search引擎search互联网info。
    supportsystem代理。
    """

    @property
    def name(self) -> str:
        return "web_search"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query",
                },
                "num_results": {
                    "type": "integer",
                    "description": "Number of results to return, default 5",
                },
            },
            "required": ["query"],
        }

    def get_timeout(self) -> float:
        return 30.0

    def get_display_summary(self) -> str:
        return "DuckDuckGo 网络search"

    async def execute(self, **kwargs) -> ToolResult:
        query = self._require_str(kwargs, "query", "Search query")
        num_results = self._optional_int(kwargs, "num_results", default=5, min_val=1, max_val=20)

        DDGS = _import_ddgs()
        if DDGS is None:
            return ToolResult.input_error("Web search requires the ddgs package. Install with: pip install ddgs")

        try:
            proxy_url = _get_proxy_url()
            ddgs_kwargs = {}
            if proxy_url:
                ddgs_kwargs["proxy"] = proxy_url

            results = []
            with DDGS(**ddgs_kwargs) as ddgs:
                for r in ddgs.text(query, max_results=num_results):
                    results.append({
                        "title": r.get("title", ""),
                        "url": r.get("href", ""),
                        "snippet": r.get("body", ""),
                    })

            if not results:
                return ToolResult.ok(f"未找towith「{query}」相关's结果")

            return ToolResult.ok(
                output=f"search「{query}」找to {len(results)} 条结果",
                data={"query": query, "results": results},
            )
        except Exception as e:
            logger.error(f"网络searchtoolexecutefailed: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))
