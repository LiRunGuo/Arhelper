"""
ConversationManager — 多对话管理

参考 AstrBot 的 ConversationManager，实现 Session → 多 Conversation 的映射。
每个用户会话（unified_msg_origin）可以有多个对话，支持新建、切换、删除。

核心 API：
- get_or_create(session_id) → str  获取当前对话 ID
- new_conversation(session_id) → str  新建对话并切换
- switch_conversation(session_id, conv_id)  切换对话
- delete_conversation(session_id, conv_id)  删除对话
- list_conversations(session_id) → List[Conversation]  列出所有对话
- add_message(conv_id, role, content)  添加消息到历史
- get_history(conv_id, max_turns) → List[dict]  获取最近 N 轮历史
"""

import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


class ConversationManager:
    """多对话管理器

    管理 Session → Conversation 的映射关系。
    每个 session 维护一个 active_conversation_id 标记当前对话。
    """

    def __init__(self, db_manager=None):
        self._db = db_manager
        # 内存缓存：session_id → active_conversation_id
        self._active_conv: Dict[str, str] = {}
        # 内存缓存：conv_id → Conversation（热数据）
        self._conv_cache: Dict[str, Any] = {}

    @contextmanager
    def _session_scope(self):
        """统一 DB session 生命周期管理。

        替代旧 `_get_session()` + 手动 try/commit/rollback：
        - 不再泄漏 SQLAlchemy session（旧代码 14 处都没 close）
        - 异常自动 rollback + 记日志，不向调用方抛出
        - 无 db_manager 时 yield None，调用方自行处理回退路径

        用法：
            with self._session_scope() as session:
                if session is None:
                    return None  # 无数据库时回退
                ...
        """
        if not self._db:
            yield None
            return
        session = self._db.get_session()
        try:
            yield session
        except Exception as e:
            try:
                session.rollback()
            except Exception:
                pass
            logger.error(f"DB 操作失败: {e}", exc_info=True)
            raise
        finally:
            try:
                session.close()
            except Exception:
                pass

    def _get_session(self):
        """**已弃用** — 仅为向后兼容外部调用方保留。

        新代码请使用 `with self._session_scope() as session:`。
        外部测试代码（如 conversation_manager._get_session()）通过此 stub 仍可工作。
        """
        if self._db:
            return self._db.get_session()
        return None

    def get_or_create(self, session_id: str, platform_id: str = "") -> str:
        """获取当前对话 ID，如果不存在则创建

        Args:
            session_id: 统一消息来源标识（unified_msg_origin）
            platform_id: 来源平台

        Returns:
            当前对话的 ID
        """
        # 检查内存缓存
        if session_id in self._active_conv:
            conv_id = self._active_conv[session_id]
            if conv_id in self._conv_cache:
                return conv_id

        # 从数据库查找
        conv_id = self._find_active_conversation(session_id)
        if conv_id:
            self._active_conv[session_id] = conv_id
            return conv_id

        # 创建新对话
        return self.new_conversation(session_id, platform_id=platform_id)

    def new_conversation(self, session_id: str, title: str = "", platform_id: str = "") -> str:
        """新建对话并切换为当前活跃对话

        Args:
            session_id: 统一消息来源标识
            title: 对话标题
            platform_id: 来源平台

        Returns:
            新对话的 ID
        """
        from arh.data.models import Conversation

        conv_id = str(uuid.uuid4())
        now = datetime.utcnow()

        conv = Conversation(
            id=conv_id,
            user_id=session_id,
            platform_id=platform_id,
            title=title or f"对话 {datetime.now().strftime('%m-%d %H:%M')}",
            persona_id="default",
            history=[],
            token_usage=0,
            is_active=True,
            created_at=now,
            updated_at=now,
        )

        # 将旧的活跃对话标记为非活跃
        if session_id in self._active_conv:
            old_conv_id = self._active_conv[session_id]
            self._deactivate_conversation(old_conv_id)

        # 保存到数据库（context manager 保证 close + rollback）
        try:
            with self._session_scope() as session:
                if session is not None:
                    session.add(conv)
                    session.commit()
        except Exception:
            # 已在 _session_scope 内记日志，这里不让异常打断主流程
            pass

        # 更新缓存
        self._active_conv[session_id] = conv_id
        self._conv_cache[conv_id] = conv

        logger.debug(f"新建对话: {conv_id}, session={session_id}")
        return conv_id

    def switch_conversation(self, session_id: str, conv_id: str) -> bool:
        """切换到指定对话"""
        conv = self._get_conversation(conv_id)
        if not conv or conv.user_id != session_id:
            return False

        # 将旧的活跃对话标记为非活跃
        if session_id in self._active_conv:
            old_conv_id = self._active_conv[session_id]
            self._deactivate_conversation(old_conv_id)

        # 激活新对话
        conv.is_active = True
        self._save_conversation(conv)

        self._active_conv[session_id] = conv_id
        self._conv_cache[conv_id] = conv
        logger.debug(f"切换对话: {conv_id}, session={session_id}")
        return True

    def delete_conversation(self, session_id: str, conv_id: str) -> bool:
        """删除指定对话"""
        conv = self._get_conversation(conv_id)
        if not conv or conv.user_id != session_id:
            return False

        # 从数据库删除
        ok = True
        try:
            with self._session_scope() as session:
                if session is not None:
                    session.delete(conv)
                    session.commit()
        except Exception:
            ok = False

        if not ok:
            return False

        # 更新缓存
        self._conv_cache.pop(conv_id, None)
        if self._active_conv.get(session_id) == conv_id:
            del self._active_conv[session_id]

        logger.debug(f"删除对话: {conv_id}, session={session_id}")
        return True

    def list_conversations(self, session_id: str) -> List[Any]:
        """列出指定会话的所有对话"""
        from arh.data.models import Conversation

        try:
            with self._session_scope() as session:
                if session is None:
                    return []
                convs = session.query(Conversation).filter(
                    Conversation.user_id == session_id
                ).order_by(Conversation.updated_at.desc()).all()
                session.expunge_all()
                return convs
        except Exception:
            return []

    def add_message(self, conv_id: str, role: str, content: str) -> None:
        """添加消息到对话历史"""
        conv = self._get_conversation(conv_id)
        if not conv:
            logger.warning(f"对话不存在: {conv_id}")
            return

        history = conv.history or []
        history.append({"role": role, "content": content})
        conv.history = history
        conv.updated_at = datetime.utcnow()
        self._save_conversation(conv)

        # 更新缓存
        self._conv_cache[conv_id] = conv

    def get_history(self, conv_id: str, max_turns: int = 10) -> List[dict]:
        """获取对话历史"""
        conv = self._get_conversation(conv_id)
        if not conv or not conv.history:
            return []

        history = conv.history
        # 保留最近 max_turns * 2 条消息
        max_messages = max_turns * 2
        if len(history) > max_messages:
            history = history[-max_messages:]

        return history

    def _find_active_conversation(self, session_id: str) -> Optional[str]:
        """从数据库查找活跃对话"""
        from arh.data.models import Conversation

        try:
            with self._session_scope() as session:
                if session is None:
                    return None
                conv = session.query(Conversation).filter(
                    Conversation.user_id == session_id,
                    Conversation.is_active == True,
                ).order_by(Conversation.updated_at.desc()).first()
                if conv:
                    session.expunge(conv)
                    self._conv_cache[conv.id] = conv
                    return conv.id
        except Exception:
            pass
        return None

    def _get_conversation(self, conv_id: str):
        """获取对话对象"""
        from arh.data.models import Conversation

        # 检查缓存
        if conv_id in self._conv_cache:
            return self._conv_cache[conv_id]

        # 从数据库查找
        try:
            with self._session_scope() as session:
                if session is None:
                    return None
                conv = session.query(Conversation).filter(
                    Conversation.id == conv_id
                ).first()
                if conv:
                    session.expunge(conv)
                    self._conv_cache[conv_id] = conv
                return conv
        except Exception:
            return None

    def _save_conversation(self, conv) -> None:
        """保存对话到数据库"""
        try:
            with self._session_scope() as session:
                if session is not None:
                    session.merge(conv)
                    session.commit()
        except Exception:
            pass

    def _deactivate_conversation(self, conv_id: str) -> None:
        """将对话标记为非活跃"""
        conv = self._get_conversation(conv_id)
        if conv and conv.is_active:
            conv.is_active = False
            self._save_conversation(conv)
            self._conv_cache[conv_id] = conv


# 全局单例
conversation_manager = ConversationManager()


def get_conversation_manager() -> ConversationManager:
    """获取全局 ConversationManager 实例"""
    return conversation_manager
