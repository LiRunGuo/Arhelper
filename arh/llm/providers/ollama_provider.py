"""
Ollama 本地模型提供商

通过 OpenAI 兼容接口（http://localhost:11434/v1）接入本地 Ollama 模型。
支持 Function Calling（部分模型支持）。
"""

import json
from typing import Any, Dict, List, Optional

from arh.llm.base import BaseLLMProvider, LLMResponse, ToolCall
from arh.core.logger import get_logger

logger = get_logger(__name__)


class OllamaProvider(BaseLLMProvider):
    """Ollama 本地模型提供商

    通过 OpenAI 兼容接口接入本地 Ollama 模型。
    支持 Function Calling（需要模型本身支持，如 qwen2.5、llama3.1+）。
    """

    provider_name = "ollama"

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        # Ollama 默认地址
        if not self.base_url:
            self.base_url = "http://localhost:11434/v1"
        if not self.api_key:
            self.api_key = "ollama"  # Ollama 不需要 API key，但 OpenAI SDK 要求非空
        if not self.model:
            self.model = "qwen2.5"

    async def chat(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        """调用 Ollama API（OpenAI 兼容接口）"""
        model = model or self.model
        temperature = temperature if temperature is not None else self.temperature
        max_tokens = max_tokens or self.max_tokens

        try:
            from openai import AsyncOpenAI

            client = AsyncOpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
            )

            kwargs = {
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }

            # 部分模型支持 Function Calling
            if tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = "auto"

            response = await client.chat.completions.create(**kwargs)

            # 响应结构校验
            from arh.llm.response_validator import (
                validate_openai_response, safe_getattr_chain,
            )
            validate_openai_response(response, model=model)

            choice = response.choices[0]
            message = choice.message

            # 解析工具调用
            tool_calls = []
            if hasattr(message, "tool_calls") and message.tool_calls:
                for tc in message.tool_calls:
                    if not (tc and tc.function and tc.function.name):
                        logger.warning(f"[Ollama] 跳过空 name 的 tool_call: {tc!r}")
                        continue
                    tool_calls.append(ToolCall(
                        id=tc.id or "",
                        name=tc.function.name,
                        arguments=tc.function.arguments or "{}",
                    ))

            return LLMResponse(
                content=message.content or "",
                model=getattr(response, "model", model) or model,
                usage={
                    "prompt_tokens": safe_getattr_chain(response, "usage", "prompt_tokens", default=0),
                    "completion_tokens": safe_getattr_chain(response, "usage", "completion_tokens", default=0),
                    "total_tokens": safe_getattr_chain(response, "usage", "total_tokens", default=0),
                },
                finish_reason=getattr(choice, "finish_reason", None) or "stop",
                tool_calls=tool_calls,
            )

        except ImportError as e:
            raise ImportError(f"请安装 openai 包: pip install openai（原始错误: {e}）")
        except Exception as e:
            error_str = str(e)
            if "Connection" in error_str or "connect" in error_str.lower():
                logger.error(f"Ollama 连接失败，请确保 Ollama 正在运行: {e}")
                raise ConnectionError(f"无法连接 Ollama 服务（{self.base_url}），请确保已启动 Ollama。") from e
            if "404" in error_str and "model" in error_str.lower():
                logger.error(f"[Ollama] 模型 '{model}' 未安装: {e}")
                raise FileNotFoundError(
                    f"Ollama 本地没有模型 '{model}'。请先运行: ollama pull {model}"
                ) from e
            logger.error(f"[Ollama] API 调用失败: {e}")
            raise
