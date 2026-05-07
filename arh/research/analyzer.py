"""
论文解析模块

提供论文核心内容解析功能。
增强：尝试通过 Arxiv HTML 页面获取更多内容，而非仅依赖标题和摘要。
"""

import asyncio
from typing import Any, Dict, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


# HTML 抓取硬上限（不超过工具总超时的 1/4）
ARXIV_HTML_FETCH_TIMEOUT = 12.0


async def _fetch_arxiv_html_content_inner(url: str) -> str:
    try:
        import httpx
        import re
        import os

        # 从 abs URL 转换为 html URL
        html_url = url.replace("/abs/", "/html/")
        if "/html/" not in html_url:
            return ""

        proxy_url = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
        client_kwargs = {
            "timeout": 10.0,
            "follow_redirects": True,
            "http1": True,
            "http2": False,
        }
        if proxy_url:
            client_kwargs["proxy"] = proxy_url

        async with httpx.AsyncClient(**client_kwargs) as client:
            response = await client.get(html_url)
            if response.status_code != 200:
                return ""
            html = response.text

        # 提取文本
        html = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", html, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", html)
        text = re.sub(r"\s+", " ", text).strip()

        return text[:5000]
    except Exception as e:
        logger.debug(f"获取论文 HTML 内容失败: {e}")
        return ""


async def _fetch_arxiv_html_content(url: str) -> str:
    """尝试获取 Arxiv 论文的 HTML 版本内容（带硬超时保护）

    超时时返回空串，让上层降级到"仅摘要分析"，避免拖死 analyze_paper 工具。
    """
    try:
        return await asyncio.wait_for(
            _fetch_arxiv_html_content_inner(url),
            timeout=ARXIV_HTML_FETCH_TIMEOUT,
        )
    except asyncio.TimeoutError:
        logger.warning(f"Arxiv HTML 抓取超时 ({ARXIV_HTML_FETCH_TIMEOUT}s): {url}")
        return ""


class PaperAnalyzer:
    """论文解析器

    解析论文核心内容，尝试获取正文以增强分析深度。
    """

    async def analyze(self, paper_url: str, title: str = "", abstract: str = "") -> str:
        """解析论文核心内容"""
        try:
            from arh.llm.registry import llm_registry
            from arh.llm.prompt import PromptTemplates
            from arh.core.config import get_config

            # 尝试获取更多正文内容（带超时保护）
            content = ""
            if "arxiv.org" in paper_url:
                content = await _fetch_arxiv_html_content(paper_url)
            if not content:
                content = "（仅基于摘要分析，正文未获取到）"

            config = get_config()
            provider_cls = llm_registry.get(config.llm.provider)
            if provider_cls:
                provider = provider_cls(config.llm.model_dump())
                prompt = PromptTemplates.render(
                    PromptTemplates.PAPER_ANALYSIS,
                    title=title or "未知标题",
                    abstract=abstract or "暂无摘要",
                    content=content[:3000],
                )
                # LLM 调用也加 30s 超时（防止极端慢）
                response = await asyncio.wait_for(
                    provider.chat([{"role": "user", "content": prompt}]),
                    timeout=30.0,
                )
                return response.content
        except asyncio.TimeoutError:
            logger.warning("论文解析 LLM 调用超时")
            return f"论文解析超时（{title or paper_url}），可仅依据摘要进行讨论。"
        except Exception as e:
            logger.error(f"论文解析失败: {e}")

        return "论文解析功能需要配置 LLM 后使用。"


# 全局实例
paper_analyzer = PaperAnalyzer()
