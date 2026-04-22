"""
内容摘要模块

基于 LLM 的内容摘要生成。
"""

from typing import Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


class Summarizer:
    """内容摘要器"""

    async def summarize(
        self,
        text: str,
        max_length: int = 100,
        language: str = "zh",
    ) -> str:
        """生成摘要

        Args:
            text: 原始文本
            max_length: 摘要最大字数
            language: 输出语言

        Returns:
            摘要文本
        """
        try:
            from arh.llm.registry import llm_registry
            from arh.core.config import get_config

            config = get_config()
            provider_cls = llm_registry.get(config.llm.provider)
            if provider_cls:
                provider = provider_cls(config.llm.model_dump())
                return await provider.summarize(text, max_length)
        except Exception as e:
            logger.error(f"LLM 摘要生成失败: {e}")

        # 降级：截取前 max_length 字符
        return text[:max_length] + "..." if len(text) > max_length else text


# 全局实例
summarizer = Summarizer()
