"""
Anthropic Claude LLM 提供商（骨架）
"""

from typing import Any, Dict, List, Optional

from arh.llm.base import BaseLLMProvider, LLMResponse
from arh.core.logger import get_logger

logger = get_logger(__name__)


class AnthropicProvider(BaseLLMProvider):
    """Anthropic Claude API 提供商"""

    provider_name = "anthropic"

    async def chat(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> LLMResponse:
        # TODO: 实现 Anthropic API 调用
        raise NotImplementedError("Anthropic 提供商尚未实现，欢迎贡献代码")
