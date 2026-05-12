"""
PersonaManager — 人格管理系统

参考 AstrBot 的 PersonaManager，支持多个 AI 人格，每个对话可绑定不同人格。

预置人格（2 个，用户确认）：
1. "default" — 通用 AI 助手，温和友好
2. "research" — 科研助手，聚焦论文检索、领域分析、研究建议

核心 API：
- get_default() → Persona       获取默认人格
- get(persona_id) → Persona      获取指定人格
- list_all() → List[Persona]     列出所有人格
- create(name, system_prompt) → Persona  创建人格
- resolve_for_conversation(conv_id) → Persona  按优先级解析人格
"""

from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)

# 预置人格系统提示词
DEFAULT_SYSTEM_PROMPT = """你是一个友好且知识渊博的 AI 助手。你擅长：
- 回答各类问题
- 进行有趣的对话
- 提供实用的建议

请用清晰、友好的方式回复用户。"""

RESEARCH_SYSTEM_PROMPT = """你是一个专业的科研助手，专注于学术研究和论文分析。你擅长：
- 论文检索与推荐：根据用户的研究方向推荐相关论文
- 研究趋势分析：分析特定领域的研究热点和发展趋势
- 论文解读：深入解读论文的方法、贡献和局限性
- 研究建议：为用户提供选题、实验设计、写作等方面的建议
- 领域知识：熟悉人工智能、机器学习、自然语言处理等前沿领域

请用严谨、专业的学术语言回复，必要时引用具体论文和方法。"""


class PersonaManager:
    """人格管理器

    管理多个 AI 人格，支持预置人格和自定义人格。
    每个对话可绑定不同人格，通过 resolve_for_conversation 按优先级解析。
    """

    def __init__(self, db_manager=None):
        self._db = db_manager
        self._cache: Dict[str, Any] = {}
        self._initialized = False

    @contextmanager
    def _session_scope(self):
        """统一 DB session 生命周期管理（参考 ConversationManager._session_scope）。

        替代 7 处手写 try/commit/rollback：
        - 不再泄漏 session（旧代码全无 close 调用）
        - 异常自动 rollback + 记日志
        - 无 db_manager 时 yield None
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
        """**已弃用** — 仅为向后兼容外部测试代码保留。"""
        if self._db:
            return self._db.get_session()
        return None

    def init(self) -> None:
        """初始化预置人格"""
        if self._initialized:
            return

        # 确保预置人格存在
        self._ensure_default_personas()
        self._initialized = True
        logger.info("PersonaManager 初始化完成")

    def _ensure_default_personas(self) -> None:
        """确保预置人格存在"""
        from arh.data.models import Persona

        try:
            with self._session_scope() as session:
                if session is None:
                    return
                # 检查是否已存在预置人格
                existing = session.query(Persona).filter(
                    Persona.id.in_(["default", "research"])
                ).all()

                existing_ids = {p.id for p in existing}

                if "default" not in existing_ids:
                    default = Persona(
                        id="default",
                        name="通用助手",
                        system_prompt=DEFAULT_SYSTEM_PROMPT,
                        description="友好且知识渊博的 AI 助手，适合日常对话和问题解答。",
                        is_default=True,
                        created_at=datetime.utcnow(),
                    )
                    session.add(default)

                if "research" not in existing_ids:
                    research = Persona(
                        id="research",
                        name="科研助手",
                        system_prompt=RESEARCH_SYSTEM_PROMPT,
                        description="专业的科研助手，聚焦论文检索、领域分析和研究建议。",
                        is_default=False,
                        created_at=datetime.utcnow(),
                    )
                    session.add(research)

                session.commit()
        except Exception:
            pass

    def get_default(self):
        """获取默认人格"""
        return self.get("default")

    def get(self, persona_id: str):
        """获取指定人格"""
        from arh.data.models import Persona

        # 检查缓存
        if persona_id in self._cache:
            return self._cache[persona_id]

        try:
            with self._session_scope() as session:
                if session is None:
                    return None
                persona = session.query(Persona).filter(
                    Persona.id == persona_id
                ).first()
                if persona:
                    session.expunge(persona)
                    self._cache[persona_id] = persona
                return persona
        except Exception:
            return None

    def list_all(self) -> List[Any]:
        """列出所有人格"""
        from arh.data.models import Persona

        try:
            with self._session_scope() as session:
                if session is None:
                    return []
                personas = session.query(Persona).order_by(
                    Persona.is_default.desc(),
                    Persona.created_at.asc(),
                ).all()
                session.expunge_all()
                return personas
        except Exception:
            return []

    def create(self, persona_id: str, name: str, system_prompt: str, description: str = "") -> Any:
        """创建自定义人格"""
        from arh.data.models import Persona

        try:
            with self._session_scope() as session:
                if session is None:
                    return None
                persona = Persona(
                    id=persona_id,
                    name=name,
                    system_prompt=system_prompt,
                    description=description,
                    is_default=False,
                    created_at=datetime.utcnow(),
                )
                session.add(persona)
                session.commit()
                session.expunge(persona)
                self._cache[persona_id] = persona
                logger.info(f"创建人格: {persona_id} ({name})")
                return persona
        except Exception:
            return None

    def update(self, persona_id: str, **kwargs) -> bool:
        """更新人格"""
        from arh.data.models import Persona

        try:
            with self._session_scope() as session:
                if session is None:
                    return False
                persona = session.query(Persona).filter(
                    Persona.id == persona_id
                ).first()
                if not persona:
                    return False

                for key, value in kwargs.items():
                    if hasattr(persona, key):
                        setattr(persona, key, value)

                session.commit()
                # 更新缓存
                session.expunge(persona)
                self._cache[persona_id] = persona
                return True
        except Exception:
            return False

    def delete(self, persona_id: str) -> bool:
        """删除人格（预置人格不可删除）"""
        if persona_id in ("default", "research"):
            logger.warning(f"预置人格不可删除: {persona_id}")
            return False

        from arh.data.models import Persona

        try:
            with self._session_scope() as session:
                if session is None:
                    return False
                persona = session.query(Persona).filter(
                    Persona.id == persona_id
                ).first()
                if not persona:
                    return False

                session.delete(persona)
                session.commit()
                self._cache.pop(persona_id, None)
                logger.info(f"删除人格: {persona_id}")
                return True
        except Exception:
            return False

    def resolve_for_conversation(self, conv_id: str = None, persona_id: str = None):
        """按优先级解析人格

        优先级：persona_id 参数 > conversation.persona_id > default

        Args:
            conv_id: 对话 ID
            persona_id: 指定的人格 ID

        Returns:
            Persona 对象
        """
        # 1. 指定的人格 ID
        if persona_id:
            persona = self.get(persona_id)
            if persona:
                return persona

        # 2. 从对话获取人格
        if conv_id:
            from arh.data.conversation import conversation_manager
            conv = conversation_manager._get_conversation(conv_id)
            if conv and conv.persona_id:
                persona = self.get(conv.persona_id)
                if persona:
                    return persona

        # 3. 默认人格
        return self.get_default()


# 全局单例
persona_manager = PersonaManager()


def get_persona_manager() -> PersonaManager:
    """获取全局 PersonaManager 实例"""
    return persona_manager
