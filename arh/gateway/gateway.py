"""
Gateway — 中心化控制面

参考 OpenClaw 's Hub-Spoke 星型架构：
所有通道（CLI、Telegram、Feishu、WeChat）→ Gateway → AgentRuntime

职责：
- 通道适配器生命周期管理（init/start/stop）
- 消息路由（通ed MessageRouter）
- 会话管理（SessionStore）
- 安全策略（SecurityGuard）
- API 服务（FastAPI）

设计简化（相比 OpenClaw）：
- 单process、单用户（not做多租户）
- 直接functioncall（not用 WebSocket/JSON-RPC）
- 通道适配器仍用 BaseAdapter + Mixin，not换interface
"""

import asyncio
from typing import Any, Awaitable, Callable, Dict, List, Optional

from arh.core.logger import get_logger
from arh.gateway.base import BaseAdapter, UnifiedMessage, OutboundMixin
from arh.gateway.registry import adapter_registry
from arh.gateway.router import MessageRouter, RuntimeDispatchFn
from arh.gateway.security import SecurityGuard
from arh.gateway.session_store import SessionStore

logger = get_logger(__name__)


class Gateway:
    """消息网关（Hub-Spoke 架构's Hub）

    使用方式：
        gw = Gateway(config)
        gw.set_default_runtime(runtime.dispatch)
        await gw.init()
        await gw.start()  # 阻塞
    """

    def __init__(
        self,
        config: Any,
        conversation_manager: Any = None,
    ):
        """
        Args:
            config: globalconfigobject（arh.core.config 's ARHConfig）
            conversation_manager: optional ConversationManager（not则 SessionStore not做持久化）
        """
        self.config = config
        self.adapters: Dict[str, BaseAdapter] = {}
        self._running = False
        self._api_server = None

        # 核心component
        self.session_store = SessionStore(conversation_manager=conversation_manager)

        # 构建 SecurityGuard（read gateway.security config）
        security_cfg = getattr(config.gateway, "security", None)
        self.security = SecurityGuard(
            dm_whitelist=getattr(security_cfg, "dm_whitelist", None) if security_cfg else None,
            group_whitelist=getattr(security_cfg, "group_whitelist", None) if security_cfg else None,
            blacklist=getattr(security_cfg, "blacklist", None) if security_cfg else None,
            rate_limit_per_min=getattr(security_cfg, "rate_limit", 30) if security_cfg else 30,
            auth_mode=getattr(security_cfg, "auth_mode", "none") if security_cfg else "none",
            auth_token=getattr(security_cfg, "token", "") if security_cfg else "",
            auth_password=getattr(security_cfg, "password", "") if security_cfg else "",
        )

        # Router
        self.router = MessageRouter(self.session_store, self.security)
        self._default_stream_dispatch = None  # 流式 runtime 's dispatch_stream function

    # ---- Runtime 注册 ----

    def set_default_runtime(self, dispatch_fn: RuntimeDispatchFn) -> None:
        """set默认 Runtime 's dispatch function（非流式，兼容path）"""
        self.router.set_default_runtime(dispatch_fn)

    def register_runtime_route(self, channel: str, dispatch_fn: RuntimeDispatchFn) -> None:
        """为指定通道注册专属 Runtime"""
        self.router.register_route(channel, dispatch_fn)

    def set_default_stream_runtime(self, dispatch_stream_fn) -> None:
        """set默认 Runtime 's流式 dispatch function

        所有support流式's通道适配器（如 CLI）会优先用此回调，
        逐个 yield StreamEvent 给适配器渲染。
        """
        self._default_stream_dispatch = dispatch_stream_fn
        # 同时挂to所有适配器
        for ch, adapter in self.adapters.items():
            try:
                adapter.register_stream_callback(self._make_stream_handler(ch))
            except Exception as e:
                logger.debug(f"通道 {ch} notsupport stream_callback: {e}")
            # 给适配器注入command/skill provider（用于自动补全）
            try:
                if hasattr(adapter, "set_command_provider"):
                    adapter.set_command_provider(
                        lambda: list(self.router._command_handlers.keys())
                    )
                if hasattr(adapter, "set_skill_provider"):
                    def _skill_names():
                        try:
                            from arh.skills.loader import skill_loader
                            return list(skill_loader.list_skills())
                        except Exception:
                            return []
                    adapter.set_skill_provider(_skill_names)
            except Exception as e:
                logger.debug(f"通道 {ch} 注入 provider failed: {e}")

    def _make_stream_handler(self, channel: str):
        """generate给适配器使用's stream handler，会自动做 session parse、安全check、command短路"""
        async def handler(message):
            # 1. 安全check
            decision = self.security.check(message)
            if not decision.allowed:
                from arh.core.stream_events import ErrorEvent
                yield ErrorEvent(message=f"安全拒绝: {decision.reason}", stage="security")
                return

            # 2. 会话parse
            session = self.session_store.resolve(message)

            # 2.5 通知 adapter 记下 session（供 /quit 时做 session reflection）
            try:
                adapter = self.adapters.get(channel)
                if adapter is not None:
                    # 仅 CLI 场景需要；其他通道可通ed hook 各自实现
                    setattr(adapter, "_last_session", session)
            except Exception:
                pass

            # 3. command短路
            cmd_match = self.router._match_command(message.content)
            if cmd_match is not None:
                from arh.core.stream_events import StreamStart, TextComplete, StreamEnd
                handler_fn, args = cmd_match
                yield StreamStart(session_id=session.session_id, user_query=message.content)
                try:
                    reply = await handler_fn(message, session, args)
                except Exception as e:
                    reply = f"commandexecutefailed: {e}"
                # command回复用 plain format —— 避免 Markdown 渲染器折row挤压等宽table
                yield TextComplete(text=reply or "", is_final=True, format="plain")
                yield StreamEnd(success=True)
                return

            # 4. 派发给 stream runtime
            if self._default_stream_dispatch is None:
                from arh.core.stream_events import ErrorEvent
                yield ErrorEvent(message="未注册流式 Runtime", stage="dispatch_stream")
                return

            request = {"message": message, "session": session}
            # 顶层兜底：runtime.dispatch_stream 自己有 try/except 兜底，
            # 这里is双保险——防止 generator 自身被外部exception打断时，UI 至少
            # 能看to ErrorEvent + StreamEnd 而notisNone白回复
            try:
                async for ev in self._default_stream_dispatch(request):
                    yield ev
            except Exception as e:
                logger.error(
                    f"[Gateway] dispatch_stream exception逃逸to gateway 层: {e}",
                    exc_info=True,
                )
                from arh.core.stream_events import (
                    ErrorEvent as _EE, StreamEnd as _SE,
                )
                yield _EE(
                    message=f"派发failed: {type(e).__name__}: {e}",
                    stage="gateway.dispatch_stream",
                )
                yield _SE(
                    total_turns=0, total_tool_calls=0, total_tokens=0, success=False,
                )

        return handler

    def set_conversation_manager(self, cm: Any) -> None:
        """后期注入 ConversationManager"""
        self.session_store.set_conversation_manager(cm)

    # ---- 生命周期 ----

    async def init(self) -> None:
        """initialization Gateway：注册/instance化适配器"""
        logger.info("[Gateway] initialization中...")

        adapter_registry.auto_discover()
        logger.info(f"[Gateway] 可用通道: {adapter_registry.list_channels()}")

        enabled_channels = self.config.gateway.enabled_channels
        for channel in enabled_channels:
            adapter_cls = adapter_registry.get(channel)
            if adapter_cls is None:
                logger.warning(f"[Gateway] 通道适配器未找to: {channel}")
                continue

            channel_config = self._get_channel_config(channel)
            try:
                adapter = adapter_cls(channel_config)
                await adapter.init()
                adapter.register_message_callback(self._on_adapter_message)
                self.adapters[channel] = adapter
                logger.info(f"[Gateway] 适配器就绪: {channel}")
            except Exception as e:
                logger.error(f"[Gateway] 适配器initializationfailed: {channel}, error: {e}")

        logger.info(f"[Gateway] 已enable通道: {list(self.adapters.keys())}")

    async def start(self) -> None:
        """start Gateway：run API 服务 + 所有通道监听"""
        if self._running:
            logger.warning("[Gateway] 已inrun")
            return
        self._running = True
        logger.info("[Gateway] start中...")

        tasks: List[asyncio.Task] = []

        # start FastAPI
        try:
            from arh.gateway.api import create_app
            import uvicorn

            api_app = create_app()
            host = self.config.gateway.host
            port = self.config.gateway.port
            cfg = uvicorn.Config(
                api_app, host=host, port=port,
                log_level="warning",   # 静默 "Started server process" 等 INFO 噪音
                access_log=False,      # not打 HTTP 访问logto控制台
            )
            self._api_server = uvicorn.Server(cfg)
            tasks.append(asyncio.create_task(self._api_server.serve()))
            logger.info(f"[Gateway] API 服务: http://{host}:{port}")
        except ImportError:
            logger.warning("[Gateway] uvicorn 未安装，API 服务skip")
        except Exception as e:
            logger.error(f"[Gateway] API 服务startfailed: {e}")

        # start所有适配器
        for name, adapter in self.adapters.items():
            logger.info(f"[Gateway] start通道: {name}")
            tasks.append(asyncio.create_task(self._run_adapter(name, adapter)))

        if not tasks:
            logger.warning("[Gateway] 没有可用's服务通道")
            return

        await asyncio.gather(*tasks, return_exceptions=True)

    async def stop(self) -> None:
        """优雅stop"""
        if not self._running:
            return
        self._running = False
        logger.info("[Gateway] stop中...")

        if self._api_server:
            self._api_server.should_exit = True

        for name, adapter in self.adapters.items():
            try:
                await adapter.stop_listening()
            except Exception as e:
                logger.error(f"[Gateway] stop通道 {name} failed: {e}")

        logger.info("[Gateway] 已stop")

    # ---- 内部辅助 ----

    async def _run_adapter(self, name: str, adapter: BaseAdapter) -> None:
        try:
            await adapter.start_listening()
        except Exception as e:
            logger.error(f"[Gateway] 通道 {name} run出错: {e}")

    async def _on_adapter_message(self, message: Any) -> Optional[str]:
        """适配器回调：归一化消息并通ed Router 分发"""
        # 兼容 dict 消息（历史遗留）
        if isinstance(message, UnifiedMessage):
            unified = message
        else:
            unified = UnifiedMessage(
                channel=message.get("channel", "cli"),
                user_id=message.get("user_id", "unknown"),
                chat_id=message.get("chat_id", ""),
                content=message.get("content", ""),
                raw=message if isinstance(message, dict) else {},
                is_group=message.get("is_group", False),
                timestamp=message.get("timestamp", 0),
            )

        reply = await self.router.dispatch(unified)
        return reply

    def _get_channel_config(self, channel: str) -> Dict[str, Any]:
        config_map = {
            "telegram": self.config.telegram.model_dump(),
            "feishu": self.config.feishu.model_dump(),
            "wechat": self.config.wechat.model_dump(),
            "cli": {},
        }
        return config_map.get(channel, {})
