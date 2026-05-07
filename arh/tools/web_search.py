"""
网络搜索工具

通过 DuckDuckGo 搜索引擎获取网络信息。
支持系统代理（http_proxy/https_proxy 环境变量）。
优先使用 ddgs 包（新版），回退到 duckduckgo_search 包（旧版）。
"""

import os
from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)


def _get_proxy_url() -> str:
    """从环境变量获取代理 URL"""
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


_DESC = "搜索互联网获取信息。当用户询问实时信息、新闻或需要从网上获取资料时使用。"


class WebSearchTool(BaseTool):
    concurrency_class = "parallel_safe"

    """网络搜索工具

    使用 DuckDuckGo 搜索引擎搜索互联网信息。
    支持系统代理。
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
                    "description": "搜索查询词",
                },
                "num_results": {
                    "type": "integer",
                    "description": "返回结果数量，默认5",
                },
            },
            "required": ["query"],
        }

    def get_timeout(self) -> float:
        return 30.0

    def get_display_summary(self) -> str:
        return "DuckDuckGo 网络搜索"

    async def execute(self, **kwargs) -> ToolResult:
        query = self._require_str(kwargs, "query", "搜索查询词")
        num_results = self._optional_int(kwargs, "num_results", default=5, min_val=1, max_val=20)

        DDGS = _import_ddgs()
        if DDGS is None:
            return ToolResult.input_error("网络搜索需要安装搜索库: pip install ddgs")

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
                return ToolResult.ok(f"未找到与「{query}」相关的结果")

            return ToolResult.ok(
                output=f"搜索「{query}」找到 {len(results)} 条结果",
                data={"query": query, "results": results},
            )
        except Exception as e:
            logger.error(f"网络搜索工具执行失败: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))
