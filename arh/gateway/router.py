"""
消息路由器 — 把 UnifiedMessage 转为 AgentRequest 并分发到 AgentRuntime

参考 OpenClaw 的 MessageRouter：
消息在这里完成「归一化 → 会话查询 → 安全检查 → Runtime 派发」四步。

设计简化：
- 单用户场景只有一个默认 AgentRuntime
- 路由规则仅用 channel 做简单匹配（未来可按用户/意图分发到不同 runtime）
- 支持 / 前缀的命令快捷处理（如 /resume <task_id>）
"""

from typing import Any, Awaitable, Callable, Dict, Optional

from arh.core.logger import get_logger
from arh.gateway.base import UnifiedMessage
from arh.gateway.security import SecurityGuard
from arh.gateway.session_store import SessionInfo, SessionStore

logger = get_logger(__name__)


# Runtime 调用签名：async (request_dict) → reply_text
RuntimeDispatchFn = Callable[[Dict[str, Any]], Awaitable[Optional[str]]]
# 命令处理签名：async (message, session, args_str) → reply_text
CommandHandlerFn = Callable[[UnifiedMessage, SessionInfo, str], Awaitable[Optional[str]]]


class MessageRouter:
    """消息路由器

    把 Gateway 收到的 UnifiedMessage 分发到对应的 Runtime。
    目前只支持单 Runtime（default），后续可扩展多 Runtime 分流。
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
        """注册默认 Runtime 的 dispatch 函数"""
        self._default_runtime = dispatch_fn

    def register_route(self, channel: str, dispatch_fn: RuntimeDispatchFn) -> None:
        """注册按通道分发"""
        self._routes[channel] = dispatch_fn

    def register_command(self, prefix: str, handler: CommandHandlerFn) -> None:
        """注册 / 前缀命令处理器

        Args:
            prefix: 命令前缀（如 "/resume"，必须以 / 开头）
            handler: async (message, session, args_str) → reply
        """
        if not prefix.startswith("/"):
            prefix = "/" + prefix
        self._command_handlers[prefix] = handler
        logger.info(f"[Router] 注册命令 {prefix}")

    def _resolve_runtime(self, message: UnifiedMessage) -> Optional[RuntimeDispatchFn]:
        fn = self._routes.get(message.channel)
        return fn or self._default_runtime

    def _match_command(self, content: str):
        """如果 content 以注册的命令前缀开头，返回 (handler, args_str)；否则 None"""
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
        """处理一条消息，返回回复文本

        流程：
        1. 归一化检查（message 已是 UnifiedMessage，跳过）
        2. 会话解析
        3. 安全检查
        4. / 命令前缀检查 → 走 command handler
        5. 否则构建 request 字典，调用 Runtime
        """
        logger.info(
            f"[Router] 收到消息 [{message.channel}] {message.user_id}: "
            f"{message.content[:100]}"
        )

        # 1. 安全检查
        decision = self._security.check(message)
        if not decision.allowed:
            logger.info(f"[Router] 安全检查拒绝: {decision.reason}")
            return decision.reply_on_deny  # 可能为 None

        # 2. 会话解析
        session: SessionInfo = self._session_store.resolve(message)
        logger.debug(
            f"[Router] 会话: {session.session_id} conv={session.conversation_id}"
        )

        # 3. / 命令短路
        cmd_match = self._match_command(message.content)
        if cmd_match is not None:
            handler, args = cmd_match
            logger.info(f"[Router] 命令短路: handler={handler.__name__} args={args[:50]!r}")
            try:
                return await handler(message, session, args)
            except Exception as e:
                logger.error(f"[Router] 命令执行失败: {e}", exc_info=True)
                return f"命令执行失败: {e}"

        # 4. 找到目标 Runtime
        runtime_dispatch = self._resolve_runtime(message)
        if runtime_dispatch is None:
            logger.error("[Router] 未注册任何 Runtime，无法处理消息")
            return "系统未初始化 Agent Runtime。"

        # 5. 构建 request 并派发
        request = {
            "message": message,
            "session": session,
        }
        try:
            reply = await runtime_dispatch(request)
            return reply
        except Exception as e:
            logger.error(f"[Router] Runtime 派发失败: {e}", exc_info=True)
            return f"内部错误: {e}"
