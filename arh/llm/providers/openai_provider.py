"""
OpenAI LLM 提供商

基于 LangChain 或直接调用 OpenAI API 实现模型接入。
"""

from typing import Any, Dict, List, Optional

from arh.llm.base import BaseLLMProvider, LLMResponse
from arh.core.logger import get_logger

logger = get_logger(__name__)


class OpenAIProvider(BaseLLMProvider):
    """OpenAI API 提供商

    支持 GPT-3.5/4 及兼容接口（如 DeepSeek、通义千问等）。
    """

    provider_name = "openai"

    async def chat(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> LLMResponse:
        """调用 OpenAI Chat API"""
        model = model or self.model
        temperature = temperature if temperature is not None else self.temperature
        max_tokens = max_tokens or self.max_tokens

        try:
            from openai import AsyncOpenAI

            client = AsyncOpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
            )

            response = await client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )

            return LLMResponse(
                content=response.choices[0].message.content or "",
                model=response.model,
                usage={
                    "prompt_tokens": response.usage.prompt_tokens if response.usage else 0,
                    "completion_tokens": response.usage.completion_tokens if response.usage else 0,
                    "total_tokens": response.usage.total_tokens if response.usage else 0,
                },
                finish_reason=response.choices[0].finish_reason or "stop",
            )

        except ImportError:
            raise ImportError("请安装 openai 包: pip install openai")
        except Exception as e:
            logger.error(f"OpenAI API 调用失败: {e}")
            raise
