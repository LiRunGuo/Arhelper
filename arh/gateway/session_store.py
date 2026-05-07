"""
会话存储 — 统一管理会话态

参考 OpenClaw 的 SessionManager，
维护 session_id → conversation_id 的映射，跨通道保持一致性。

职责：
- 将 UnifiedMessage 转为 session_id（channel:type:chat_id）
- 维护会话映射，在需要时创建或查询 ConversationManager 的 conversation
- 提供 Runtime 级的会话上下文读取接口
"""

from dataclasses import dataclass
from typing import Any, Dict, Optional

from arh.core.logger import get_logger
from arh.gateway.base import UnifiedMessage

logger = get_logger(__name__)


@dataclass
class SessionInfo:
    """会话信息快照"""
    session_id: str          # 统一会话标识，如 "cli:DM:user-1"
    channel: str             # 来源通道
    user_id: str             # 用户 ID
    chat_id: str             # 聊天 ID
    conversation_id: Optional[str] = None  # 数据库中的对话 ID（可选）


class SessionStore:
    """会话存储

    管理 session_id 与 ConversationManager 的桥接。
    单用户场景简化：不做多租户隔离，只负责查询/创建对话。
    """

    def __init__(self, conversation_manager: Any = None):
        """
        Args:
            conversation_manager: ConversationManager 实例（可选，未提供则不持久化对话）
        """
        self._conversation_manager = conversation_manager

    def set_conversation_manager(self, cm: Any) -> None:
        """后期注入 ConversationManager"""
        self._conversation_manager = cm

    def resolve(self, message: UnifiedMessage) -> SessionInfo:
        """根据消息解析出会话信息

        Args:
            message: 统一消息

        Returns:
            SessionInfo，包含可能的 conversation_id
        """
        session_id = f"{message.channel}:{message.user_id}:{message.chat_id}"

        conversation_id: Optional[str] = None
        if self._conversation_manager is not None:
            try:
                conversation_id = self._conversation_manager.get_or_create(
                    session_id, platform_id=message.channel
                )
            except Exception as e:
                logger.warning(f"会话查询/创建失败: {e}")

        return SessionInfo(
            session_id=session_id,
            channel=message.channel,
            user_id=message.user_id,
            chat_id=message.chat_id,
            conversation_id=conversation_id,
        )
