"""
论文解析模块

提供论文核心内容解析功能。
"""

from typing import Any, Dict, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


class PaperAnalyzer:
    """论文解析器"""

    async def analyze(self, paper_url: str, title: str = "", abstract: str = "") -> str:
        """解析论文核心内容

        Args:
            paper_url: 论文 URL
            title: 论文标题
            abstract: 论文摘要

        Returns:
            解析内容文本
        """
        try:
            from arh.llm.registry import llm_registry
            from arh.llm.prompt import PromptTemplates
            from arh.core.config import get_config

            config = get_config()
            provider_cls = llm_registry.get(config.llm.provider)
            if provider_cls:
                provider = provider_cls(config.llm.model_dump())
                prompt = PromptTemplates.render(
                    PromptTemplates.PAPER_ANALYSIS,
                    title=title or "未知标题",
                    abstract=abstract or "暂无摘要",
                    content="（正文需要进一步获取）",
                )
                response = await provider.chat([
                    {"role": "user", "content": prompt}
                ])
                return response.content
        except Exception as e:
            logger.error(f"论文解析失败: {e}")

        return "论文解析功能需要配置 LLM 后使用。"


# 全局实例
paper_analyzer = PaperAnalyzer()
