"""
Gateway ↔ Runtime 通信契约

AgentRequest：Gateway 传给 Runtime 'srequest
AgentResponse：Runtime return给 Gateway 'sresponse

设计参考 OpenClaw 's MessageRequest/MessageResponse，
但简化为 Python dataclass，避免ed度设计。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from arh.gateway.base import UnifiedMessage
from arh.gateway.session_store import SessionInfo


@dataclass
class AgentRequest:
    """Agent request

    Gateway call Runtime 时's标准input。
    包含原始消息、会话infoandoptional'srun时覆盖parameter。
    """
    message: UnifiedMessage
    session: SessionInfo
    # optional：覆盖 Runtime 默认parameter
    tool_allow: Optional[List[str]] = None   # 限定本次可用'stool
    max_turns: Optional[int] = None          # 覆盖最大tool轮数
    persona_id: Optional[str] = None         # 指定 persona
    # 子 Agent isolated prompt（若非None，not走 ContextBuilder，直接用此 prompt）
    system_prompt_override: Optional[str] = None
    extra_context: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentResponse:
    """Agent response

    Runtime return给 Gateway 's结果。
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
        return AgentResponse(is_error=True, error_message=message, reply=f"error: {message}")
