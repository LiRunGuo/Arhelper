"""
Gateway ↔ Runtime 通信契约

AgentRequest：Gateway 传给 Runtime 的请求
AgentResponse：Runtime 返回给 Gateway 的响应

设计参考 OpenClaw 的 MessageRequest/MessageResponse，
但简化为 Python dataclass，避免过度设计。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from arh.gateway.base import UnifiedMessage
from arh.gateway.session_store import SessionInfo


@dataclass
class AgentRequest:
    """Agent 请求

    Gateway 调用 Runtime 时的标准输入。
    包含原始消息、会话信息和可选的运行时覆盖参数。
    """
    message: UnifiedMessage
    session: SessionInfo
    # 可选：覆盖 Runtime 默认参数
    tool_allow: Optional[List[str]] = None   # 限定本次可用的工具
    max_turns: Optional[int] = None          # 覆盖最大工具轮数
    persona_id: Optional[str] = None         # 指定 persona
    # 子 Agent 独立 prompt（若非空，不走 ContextBuilder，直接用此 prompt）
    system_prompt_override: Optional[str] = None
    extra_context: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentResponse:
    """Agent 响应

    Runtime 返回给 Gateway 的结果。
    """
    reply: str = ""
    is_error: bool = False
    error_message: Optional[str] = None
    tool_calls_made: int = 0
    turns: int = 0
    metadata: Dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def from_reply(text: str, **meta) -> "AgentResponse":
        return AgentResponse(reply=text, metadata=meta)

    @staticmethod
    def from_error(message: str) -> "AgentResponse":
        return AgentResponse(is_error=True, error_message=message, reply=f"错误: {message}")
