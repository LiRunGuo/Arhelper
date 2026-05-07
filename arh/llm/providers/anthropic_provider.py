"""
Anthropic Claude LLM 提供商

基于 Anthropic Python SDK 实现 Claude 模型接入。
支持 Function Calling 工具调用。
"""

import json
from typing import Any, Dict, List, Optional

from arh.llm.base import BaseLLMProvider, LLMResponse, ToolCall
from arh.core.logger import get_logger

logger = get_logger(__name__)


class AnthropicProvider(BaseLLMProvider):
    """Anthropic Claude API 提供商

    支持 Claude 3.5/4 系列模型，原生 Function Calling。
    """

    provider_name = "anthropic"

    async def chat(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        """调用 Anthropic Messages API"""
        model = model or self.model or "claude-sonnet-4-20250514"
        temperature = temperature if temperature is not None else self.temperature
        max_tokens = max_tokens or self.max_tokens or 4096

        try:
            from anthropic import AsyncAnthropic

            client = AsyncAnthropic(api_key=self.api_key)

            # 分离 system 消息（Anthropic 的 system 是独立参数）
            system_content = ""
            api_messages = []
            for msg in messages:
                if msg.get("role") == "system":
                    system_content += msg.get("content", "") + "\n"
                else:
                    api_messages.append(msg)

            kwargs = {
                "model": model,
                "messages": api_messages,
                "max_tokens": max_tokens,
            }

            if system_content.strip():
                kwargs["system"] = system_content.strip()

            if temperature is not None:
                kwargs["temperature"] = temperature

            # 转换工具格式为 Anthropic 格式
            if tools:
                anthropic_tools = self._convert_tools(tools)
                if anthropic_tools:
                    kwargs["tools"] = anthropic_tools

            response = await client.messages.create(**kwargs)

            # 解析响应
            content_text = ""
            tool_calls = []

            for block in response.content:
                if block.type == "text":
                    content_text += block.text
                elif block.type == "tool_use":
                    tool_calls.append(ToolCall(
                        id=block.id,
                        name=block.name,
                        arguments=json.dumps(block.input, ensure_ascii=False),
                    ))

            return LLMResponse(
                content=content_text,
                model=response.model,
                usage={
                    "prompt_tokens": response.usage.input_tokens if response.usage else 0,
                    "completion_tokens": response.usage.output_tokens if response.usage else 0,
                    "total_tokens": (
                        (response.usage.input_tokens + response.usage.output_tokens)
                        if response.usage else 0
                    ),
                },
                finish_reason=response.stop_reason or "end_turn",
                tool_calls=tool_calls,
            )

        except ImportError as e:
            raise ImportError(f"请安装 anthropic 包: pip install anthropic（原始错误: {e}）")
        except Exception as e:
            error_str = str(e)
            if "401" in error_str or "authentication" in error_str.lower():
                logger.error(f"Anthropic API 认证失败: {e}")
                raise PermissionError(f"Anthropic API 认证失败，请检查 API Key。错误详情: {e}") from e
            logger.error(f"Anthropic API 调用失败: {e}")
            raise

    def _convert_tools(self, openai_tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """将 OpenAI 格式工具转为 Anthropic 格式

        OpenAI: {"type": "function", "function": {"name": ..., "description": ..., "parameters": ...}}
        Anthropic: {"name": ..., "description": ..., "input_schema": ...}
        """
        anthropic_tools = []
        for tool in openai_tools:
            if tool.get("type") == "function":
                func = tool.get("function", {})
                anthropic_tools.append({
                    "name": func.get("name", ""),
                    "description": func.get("description", ""),
                    "input_schema": func.get("parameters", {}),
                })
        return anthropic_tools
