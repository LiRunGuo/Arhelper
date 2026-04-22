"""
对话上下文管理模块

管理多轮对话的上下文状态，支持会话隔离。
"""

import time
from collections import defaultdict
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


class ConversationContext:
    """单次对话上下文"""

    def __init__(self, user_id: str, chat_id: str, channel: str):
        self.user_id = user_id
        self.chat_id = chat_id
        self.channel = channel
        self.history: List[Dict[str, str]] = []  # [{"role": "user/assistant", "content": "..."}]
        self.created_at = time.time()
        self.last_active = time.time()
        self.metadata: Dict[str, Any] = {}

    def add_message(self, role: str, content: str) -> None:
        """添加消息到历史"""
        self.history.append({"role": role, "content": content})
        self.last_active = time.time()

    def get_messages(self, max_turns: int = 10) -> List[Dict[str, str]]:
        """获取最近的消息历史"""
        return self.history[-max_turns * 2:]

    def clear(self) -> None:
        """清除历史"""
        self.history.clear()


class ContextManager:
    """对话上下文管理器

    管理所有用户的对话上下文，支持自动过期清理。
    """

    def __init__(self, max_context_age: int = 3600):
        self._contexts: Dict[str, ConversationContext] = {}
        self.max_context_age = max_context_age  # 上下文最大存活时间（秒）

    def get_or_create(
        self, user_id: str, chat_id: str, channel: str
    ) -> ConversationContext:
        """获取或创建对话上下文"""
        key = f"{channel}:{chat_id}"
        if key not in self._contexts:
            self._contexts[key] = ConversationContext(user_id, chat_id, channel)
        context = self._contexts[key]
        context.last_active = time.time()
        return context

    def get(self, chat_id: str, channel: str) -> Optional[ConversationContext]:
        """获取对话上下文"""
        key = f"{channel}:{chat_id}"
        return self._contexts.get(key)

    def cleanup_expired(self) -> int:
        """清理过期的上下文

        Returns:
            清理的上下文数量
        """
        now = time.time()
        expired_keys = [
            k for k, ctx in self._contexts.items()
            if now - ctx.last_active > self.max_context_age
        ]
        for key in expired_keys:
            del self._contexts[key]
        if expired_keys:
            logger.debug(f"清理过期上下文: {len(expired_keys)} 个")
        return len(expired_keys)


# 全局上下文管理器
context_manager = ContextManager()
