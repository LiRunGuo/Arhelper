"""
网页内容获取工具

获取指定 URL 的网页内容并提取文本。
支持系统代理（http_proxy/https_proxy 环境变量）。
"""

import os
from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)


def _get_proxy_url() -> str:
    """从环境变量获取代理 URL"""
    return os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""


_DESC = "获取指定 URL 的网页内容。当需要读取某个网页的详细内容时使用。"


class WebFetchTool(BaseTool):
    concurrency_class = "parallel_safe"

    """网页内容获取工具

    获取指定 URL 的网页内容，提取主要文本信息。
    支持系统代理。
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
                    "description": "要获取内容的网页 URL",
                },
                "max_length": {
                    "type": "integer",
                    "description": "返回内容的最大字符数，默认3000",
                },
            },
            "required": ["url"],
        }

    def get_timeout(self) -> float:
        return 30.0

    def get_max_result_chars(self) -> int:
        return 12000  # 网页内容可能较长

    def get_display_summary(self) -> str:
        return "获取网页文本内容"

    async def execute(self, **kwargs) -> ToolResult:
        url = self._require_str(kwargs, "url", "网页 URL")
        max_length = self._optional_int(kwargs, "max_length", default=3000, min_val=500, max_val=20000)

        # SSRF 防护
        try:
            from arh.tools.ssrf_guard import validate_url
            validate_url(url)
        except ImportError:
            pass  # ssrf_guard 不存在时跳过
        except Exception as e:
            return ToolResult.input_error(str(e), param="url")

        try:
            import httpx

            # 构建客户端，支持代理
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
            # 清理空白
            text = re.sub(r"\s+", " ", text).strip()

            if len(text) > max_length:
                text = text[:max_length] + "..."

            return ToolResult.ok(
                output=text[:500],
                data={"url": url, "content": text, "length": len(text)},
            )
        except ImportError:
            return ToolResult.input_error("网页获取需要安装 httpx: pip install httpx")
        except Exception as e:
            logger.error(f"网页获取工具执行失败: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))
