"""
选题调研辅助模块

提供选题建议、调研报告生成和空白点识别。
"""

from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


class TopicAdvisor:
    """选题调研顾问"""

    async def suggest(self, topic: str) -> str:
        """选题建议

        Args:
            topic: 初步选题方向

        Returns:
            选题建议文本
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
                    PromptTemplates.TOPIC_RESEARCH,
                    topic=topic,
                    references="暂无相关文献数据",
                )
                response = await provider.chat([
                    {"role": "user", "content": prompt}
                ])
                return response.content
        except Exception as e:
            logger.error(f"选题建议生成失败: {e}")

        return "选题建议功能需要配置 LLM 后使用。"

    async def generate_report(self, topic: str, format: str = "markdown") -> str:
        """生成调研报告

        Args:
            topic: 选题方向
            format: 输出格式（markdown/word）

        Returns:
            调研报告文本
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
                    PromptTemplates.RESEARCH_REPORT,
                    topic=topic,
                    papers="暂无数据",
                    models="暂无数据",
                    projects="暂无数据",
                )
                response = await provider.chat([
                    {"role": "user", "content": prompt}
                ])
                return response.content
        except Exception as e:
            logger.error(f"调研报告生成失败: {e}")

        return "调研报告功能需要配置 LLM 后使用。"

    async def identify_gaps(self, field: str) -> str:
        """识别研究空白点

        Args:
            field: 研究领域

        Returns:
            空白点分析文本
        """
        try:
            from arh.llm.registry import llm_registry
            from arh.core.config import get_config

            config = get_config()
            provider_cls = llm_registry.get(config.llm.provider)
            if provider_cls:
                provider = provider_cls(config.llm.model_dump())
                response = await provider.chat([
                    {"role": "system", "content": "你是科研选题顾问，善于发现研究空白和技术痛点。"},
                    {"role": "user", "content": f"请分析 {field} 领域存在的研究空白和技术痛点，给出新颖的选题思路。"},
                ])
                return response.content
        except Exception as e:
            logger.error(f"空白点识别失败: {e}")

        return "空白点识别功能需要配置 LLM 后使用。"


# 全局实例
topic_advisor = TopicAdvisor()
