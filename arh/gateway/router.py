"""
消息路由器 — 把 UnifiedMessage 转为 AgentRequest 并分发to AgentRuntime

参考 OpenClaw 's MessageRouter：
消息in这里complete「归一化 → 会话查询 → 安全check → Runtime 派发」四步。

设计简化：
- 单用户场景只有一个默认 AgentRuntime
- 路由规则仅用 channel 做简单匹配（未来可按用户/意图分发tonot同 runtime）
- support / 前缀'scommand快捷process（如 /resume <task_id>）
"""

from typing import Any, Awaitable, Callable, Dict, Optional

from arh.core.logger import get_logger
from arh.gateway.base import UnifiedMessage
from arh.gateway.security import SecurityGuard
from arh.gateway.session_store import SessionInfo, SessionStore

logger = get_logger(__name__)


# Runtime callsign：async (request_dict) → reply_text
RuntimeDispatchFn = Callable[[Dict[str, Any]], Awaitable[Optional[str]]]
# commandprocesssign：async (message, session, args_str) → reply_text
CommandHandlerFn = Callable[[UnifiedMessage, SessionInfo, str], Awaitable[Optional[str]]]


class MessageRouter:
    """消息路由器

    把 Gateway 收to's UnifiedMessage 分发to对应's Runtime。
    目前只support单 Runtime（default），后续可扩展多 Runtime 分流。
    """

    def __init__(
        self,
        session_store: SessionStore,
        security: SecurityGuard,
    ):
        self._session_store = session_store
        self._security = security
        self._default_runtime: Optional[RuntimeDispatchFn] = None
        self._routes: Dict[str, RuntimeDispatchFn] = {}  # channel → runtime dispatch
        self._command_handlers: Dict[str, CommandHandlerFn] = {}  # "/resume" → fn

    def set_default_runtime(self, dispatch_fn: RuntimeDispatchFn) -> None:
        """注册默认 Runtime 's dispatch function"""
        self._default_runtime = dispatch_fn

    def register_route(self, channel: str, dispatch_fn: RuntimeDispatchFn) -> None:
        """注册按通道分发"""
        self._routes[channel] = dispatch_fn

    def register_command(self, prefix: str, handler: CommandHandlerFn) -> None:
        """注册 / 前缀commandprocess器

        Args:
            prefix: command前缀（如 "/resume"，required以 / 开头）
            handler: async (message, session, args_str) → reply
        """
        if not prefix.startswith("/"):
            prefix = "/" + prefix
        self._command_handlers[prefix] = handler
        logger.info(f"[Router] Registering command {prefix}")

    def _resolve_runtime(self, message: UnifiedMessage) -> Optional[RuntimeDispatchFn]:
        fn = self._routes.get(message.channel)
        return fn or self._default_runtime

    def _match_command(self, content: str):
        """if content 以注册'scommand前缀开头，return (handler, args_str)；not则 None"""
        stripped = content.strip()
        if not stripped.startswith("/"):
            return None
        # 匹配最长前缀
        for prefix in sorted(self._command_handlers.keys(), key=len, reverse=True):
            if stripped == prefix or stripped.startswith(prefix + " "):
                args = stripped[len(prefix):].strip()
                return self._command_handlers[prefix], args
        return None

    async def dispatch(self, message: UnifiedMessage) -> Optional[str]:
        """process一条消息，return回复文本

        流程：
        1. 归一化check（message 已is UnifiedMessage，skip）
        2. 会话parse
        3. 安全check
        4. / command前缀check → 走 command handler
        5. not则构建 request dict，call Runtime
        """
        logger.info(
            f"[Router] 收to消息 [{message.channel}] {message.user_id}: "
            f"{message.content[:100]}"
        )

        # 1. 安全check
        decision = self._security.check(message)
        if not decision.allowed:
            logger.info(f"[Router] 安全check拒绝: {decision.reason}")
            return decision.reply_on_deny  # 可能为 None

        # 2. 会话parse
        session: SessionInfo = self._session_store.resolve(message)
        logger.debug(
            f"[Router] 会话: {session.session_id} conv={session.conversation_id}"
        )

        # 3. / command短路
        cmd_match = self._match_command(message.content)
        if cmd_match is not None:
            handler, args = cmd_match
            logger.info(f"[Router] command短路: handler={handler.__name__} args={args[:50]!r}")
            try:
                return await handler(message, session, args)
            except Exception as e:
                logger.error(f"[Router] commandexecutefailed: {e}", exc_info=True)
                return f"commandexecutefailed: {e}"

        # 4. 找to目标 Runtime
        runtime_dispatch = self._resolve_runtime(message)
        if runtime_dispatch is None:
            logger.error("[Router] 未注册任何 Runtime，无法process消息")
            return "system未initialization Agent Runtime。"

        # 5. 构建 request 并派发
        request = {
            "message": message,
            "session": session,
        }
        try:
            reply = await runtime_dispatch(request)
            return reply
        except Exception as e:
            logger.error(f"[Router] Runtime 派发failed: {e}", exc_info=True)
            return f"内部error: {e}"
