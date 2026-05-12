"""
LLM 提供商注册with工厂

实现 LLM 提供商's注册、发现anddynamicload。
"""

from typing import Dict, Optional, Type

from arh.core.logger import get_logger
from arh.llm.base import BaseLLMProvider

logger = get_logger(__name__)


class LLMRegistry:
    """LLM 提供商注册table"""

    def __init__(self):
        self._providers: Dict[str, Type[BaseLLMProvider]] = {}

    def register(self, provider_name: str, provider_cls: Type[BaseLLMProvider]) -> None:
        """注册 LLM 提供商"""
        self._providers[provider_name] = provider_cls
        logger.debug(f"注册 LLM 提供商: {provider_name}")

    def get(self, provider_name: str) -> Optional[Type[BaseLLMProvider]]:
        """get LLM 提供商class"""
        return self._providers.get(provider_name)

    def list_providers(self) -> list:
        """column出所有已注册's提供商"""
        return list(self._providers.keys())

    def auto_discover(self) -> None:
        """自动发现并注册内置 LLM 提供商"""
        try:
            from arh.llm.providers.openai_provider import OpenAIProvider
            self.register("openai", OpenAIProvider)
        except ImportError:
            pass

        try:
            from arh.llm.providers.anthropic_provider import AnthropicProvider
            self.register("anthropic", AnthropicProvider)
        except ImportError:
            pass

        try:
            from arh.llm.providers.ollama_provider import OllamaProvider
            self.register("ollama", OllamaProvider)
        except ImportError:
            pass


# global LLM 注册table
llm_registry = LLMRegistry()
