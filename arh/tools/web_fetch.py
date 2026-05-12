"""
网页内容gettool

get指定 URL 's网页内容并提取文本。
supportsystem代理（http_proxy/https_proxy 环境变量）。
"""

import os
from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)


def _get_proxy_url() -> str:
    """from环境变量get代理 URL"""
    return os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""


_DESC = (
    "Fetch web content from a specified URL.\n"
    "Use when needing to read detailed content of a webpage.\n"
)


class WebFetchTool(BaseTool):
    concurrency_class = "parallel_safe"

    """网页内容gettool

    get指定 URL 's网页内容，提取主要文本info。
    supportsystem代理。
    """

    @property
    def name(self) -> str:
        return "web_fetch"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Web page URL to fetch content from",
                },
                "max_length": {
                    "type": "integer",
                    "description": "Maximum number of characters to return, default 3000",
                },
            },
            "required": ["url"],
        }

    def get_timeout(self) -> float:
        return 30.0

    def get_max_result_chars(self) -> int:
        return 12000  # 网页内容可能较长

    def get_display_summary(self) -> str:
        return "get网页文本内容"

    async def execute(self, **kwargs) -> ToolResult:
        url = self._require_str(kwargs, "url", "url")
        max_length = self._optional_int(kwargs, "max_length", default=3000, min_val=500, max_val=20000)

        # SSRF 防护
        try:
            from arh.tools.ssrf_guard import validate_url
            validate_url(url)
        except ImportError:
            pass  # ssrf_guard not存in时skip
        except Exception as e:
            return ToolResult.input_error(str(e), param="url")

        try:
            import httpx

            # 构建客户端，support代理
            proxy_url = _get_proxy_url()
            client_kwargs = {
                "timeout": 30.0,
                "follow_redirects": True,
                "http1": True,
                "http2": False,
            }
            if proxy_url:
                client_kwargs["proxy"] = proxy_url

            async with httpx.AsyncClient(**client_kwargs) as client:
                response = await client.get(url)
                response.raise_for_status()
                html = response.text

            # 简单提取文本（去除 HTML 标签）
            import re
            # 去除 script/style 标签
            html = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", html, flags=re.DOTALL | re.IGNORECASE)
            # 去除 HTML 标签
            text = re.sub(r"<[^>]+>", " ", html)
            # 清理None白
            text = re.sub(r"\s+", " ", text).strip()

            if len(text) > max_length:
                text = text[:max_length] + "..."

            return ToolResult.ok(
                output=text[:500],
                data={"url": url, "content": text, "length": len(text)},
            )
        except ImportError:
            return ToolResult.input_error("Web fetch requires the httpx package. Install with: pip install httpx")
        except Exception as e:
            logger.error(f"网页gettoolexecutefailed: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))
