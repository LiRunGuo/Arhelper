"""
LLM 接入基础框架

参考 OpenClaw 的模型无关设计和 AstrBot 的 LLM 调用逻辑，
实现多 LLM 模型的统一接入接口和故障转移。
"""

from abc import ABC, abstractmethod
from typing import Any, AsyncGenerator, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


class ToolCall:
    """LLM 工具调用请求"""

    def __init__(self, id: str, name: str, arguments: str):
        self.id = id          # 工具调用的唯一 ID
        self.name = name      # 工具名称
        self.arguments = arguments  # JSON 格式的参数字符串

    def parse_arguments(self) -> Dict[str, Any]:
        """解析参数 JSON

        返回解析后的字典。非 dict 结果或解析失败返回空字典，
        由 AgentLoop 层记录警告日志。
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
    """LLM 响应封装"""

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
        """是否包含工具调用"""
        return len(self.tool_calls) > 0

    def __str__(self) -> str:
        return self.content


class BaseLLMProvider(ABC):
    """LLM 提供商基类

    所有 LLM 提供商必须继承此类，实现统一的调用接口。
    参考 OpenClaw 的模型无关设计，支持同步和流式调用。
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
        """对话调用

        Args:
            messages: 消息列表，格式 [{"role": "user", "content": "..."}]
            model: 模型名称（覆盖默认配置）
            temperature: 生成温度
            max_tokens: 最大生成 token 数
            tools: OpenAI function calling 格式的工具列表

        Returns:
            LLMResponse 对象（可能包含 tool_calls）
        """
        pass

    async def chat_stream(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> AsyncGenerator[str, None]:
        """流式对话调用（可选实现）

        Args:
            同 chat 方法

        Yields:
            逐步生成的文本片段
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
            {"role": "system", "content": "你是一个科研文献摘要助手，请用简洁的中文生成摘要。"},
            {"role": "user", "content": f"请将以下内容压缩为{max_length}字以内的摘要，提炼核心信息：\n\n{text}"},
        ]
        response = await self.chat(messages, temperature=0.3)
        return response.content

    async def extract_keywords(self, text: str, top_k: int = 5) -> List[str]:
        """关键词提取（通用实现，基于 chat）

        Args:
            text: 原始文本
            top_k: 提取关键词数量

        Returns:
            关键词列表
        """
        messages = [
            {"role": "system", "content": "你是一个关键词提取助手，请从文本中提取最重要的关键词。"},
            {"role": "user", "content": f"请从以下内容中提取{top_k}个核心关键词，以JSON数组格式返回：\n\n{text}"},
        ]
        response = await self.chat(messages, temperature=0.1)
        # 简单解析关键词
        try:
            import json
            keywords = json.loads(response.content)
            if isinstance(keywords, list):
                return [str(k) for k in keywords]
        except (json.JSONDecodeError, ValueError):
            pass
        # 回退：按逗号/换行分割
        return [k.strip() for k in response.content.replace("\n", ",").split(",") if k.strip()][:top_k]
