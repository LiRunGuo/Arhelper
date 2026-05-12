"""
LLM 接入基础框架

参考 OpenClaw 's模型无关设计and AstrBot 's LLM call逻辑，
实现多 LLM 模型's统一接入interfaceand故障转移。
"""

from abc import ABC, abstractmethod
from typing import Any, AsyncGenerator, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


class ToolCall:
    """LLM toolcallrequest"""

    def __init__(self, id: str, name: str, arguments: str):
        self.id = id          # toolcall'sunique ID
        self.name = name      # toolname
        self.arguments = arguments  # JSON format'sparameterstring

    def parse_arguments(self) -> Dict[str, Any]:
        """parseparameter JSON

        returnparse后'sdict。非 dict 结果orparsefailedreturnNonedict，
        由 AgentLoop 层记录warninglog。
        """
        import json
        try:
            result = json.loads(self.arguments)
            if isinstance(result, dict):
                return result
            return {}
        except (json.JSONDecodeError, TypeError):
            return {}


class LLMResponse:
    """LLM response封装"""

    def __init__(
        self,
        content: str = "",
        model: str = "",
        usage: Optional[Dict[str, int]] = None,
        finish_reason: str = "stop",
        tool_calls: Optional[List[ToolCall]] = None,
    ):
        self.content = content
        self.model = model
        self.usage = usage or {}
        self.finish_reason = finish_reason
        self.tool_calls = tool_calls or []

    @property
    def has_tool_calls(self) -> bool:
        """isnot包含toolcall"""
        return len(self.tool_calls) > 0

    def __str__(self) -> str:
        return self.content


class BaseLLMProvider(ABC):
    """LLM 提供商基class

    所有 LLM 提供商required继承此class，实现统一'scallinterface。
    参考 OpenClaw 's模型无关设计，supportsyncand流式call。
    """

    provider_name: str = "base"

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.api_key = config.get("api_key", "")
        self.base_url = config.get("base_url")
        self.model = config.get("model", "")
        self.temperature = config.get("temperature", 0.7)
        self.max_tokens = config.get("max_tokens", 2048)

    @abstractmethod
    async def chat(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        """对话call

        Args:
            messages: 消息columntable，format [{"role": "user", "content": "..."}]
            model: 模型name（覆盖默认config）
            temperature: generate温度
            max_tokens: 最大generate token 数
            tools: OpenAI function calling format'stoolcolumntable

        Returns:
            LLMResponse object（可能包含 tool_calls）
        """
        pass

    async def chat_stream(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> AsyncGenerator[str, None]:
        """流式对话call（optional实现）

        Args:
            同 chat method

        Yields:
            逐步generate's文本片段
        """
        response = await self.chat(messages, model, temperature, max_tokens)
        yield response.content

    async def summarize(self, text: str, max_length: int = 100) -> str:
        """文本摘要（通用实现，基于 chat）

        Args:
            text: 原始文本
            max_length: 摘要最大字数

        Returns:
            摘要文本
        """
        messages = [
            {"role": "system", "content": "你is一个科研文献摘要助手，请用简洁's中文generate摘要。"},
            {"role": "user", "content": f"请将以下内容compress为{max_length}字以内's摘要，提炼核心info：\n\n{text}"},
        ]
        response = await self.chat(messages, temperature=0.3)
        return response.content

    async def extract_keywords(self, text: str, top_k: int = 5) -> List[str]:
        """关key词提取（通用实现，基于 chat）

        Args:
            text: 原始文本
            top_k: 提取关key词count

        Returns:
            关key词columntable
        """
        messages = [
            {"role": "system", "content": "你is一个关key词提取助手，请from文本中提取最重要's关key词。"},
            {"role": "user", "content": f"请from以下内容中提取{top_k}个核心关key词，以JSONarrayformatreturn：\n\n{text}"},
        ]
        response = await self.chat(messages, temperature=0.1)
        # 简单parse关key词
        try:
            import json
            keywords = json.loads(response.content)
            if isinstance(keywords, list):
                return [str(k) for k in keywords]
        except (json.JSONDecodeError, ValueError):
            pass
        # 回退：按逗号/换row分割
        return [k.strip() for k in response.content.replace("\n", ",").split(",") if k.strip()][:top_k]
