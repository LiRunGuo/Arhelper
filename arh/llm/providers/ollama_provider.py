"""
Ollama 本地模型提供商（骨架）

参考 OpenClaw 的 Local-first 理念，支持本地部署的 LLM 模型。
"""

from typing import Any, Dict, List, Optional

from arh.llm.base import BaseLLMProvider, LLMResponse
from arh.core.logger import get_logger

logger = get_logger(__name__)


class OllamaProvider(BaseLLMProvider):
    """Ollama 本地模型提供商"""

    provider_name = "ollama"

    async def chat(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> LLMResponse:
        # TODO: 实现 Ollama API 调用（通过 http://localhost:11434/api/chat）
        raise NotImplementedError("Ollama 提供商尚未实现，欢迎贡献代码")
