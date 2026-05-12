"""
Gateway — 中心化控制面

参考 OpenClaw 的 Hub-Spoke 星型架构：
所有通道（CLI、Telegram、Feishu、WeChat）→ Gateway → AgentRuntime

职责：
- 通道适配器生命周期管理（init/start/stop）
- 消息路由（通过 MessageRouter）
- 会话管理（SessionStore）
- 安全策略（SecurityGuard）
- API 服务（FastAPI）

设计简化（相比 OpenClaw）：
- 单进程、单用户（不做多租户）
- 直接函数调用（不用 WebSocket/JSON-RPC）
- 通道适配器仍用 BaseAdapter + Mixin，不换接口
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
    """消息网关（Hub-Spoke 架构的 Hub）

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
            config: 全局配置对象（arh.core.config 的 ARHConfig）
            conversation_manager: 可选 ConversationManager（否则 SessionStore 不做持久化）
        """
        self.config = config
        self.adapters: Dict[str, BaseAdapter] = {}
        self._running = False
        self._api_server = None

        # 核心组件
        self.session_store = SessionStore(conversation_manager=conversation_manager)

        # 构建 SecurityGuard（读取 gateway.security 配置）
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
        self._default_stream_dispatch = None  # 流式 runtime 的 dispatch_stream 函数

    # ---- Runtime 注册 ----

    def set_default_runtime(self, dispatch_fn: RuntimeDispatchFn) -> None:
        """设置默认 Runtime 的 dispatch 函数（非流式，兼容路径）"""
        self.router.set_default_runtime(dispatch_fn)

    def register_runtime_route(self, channel: str, dispatch_fn: RuntimeDispatchFn) -> None:
        """为指定通道注册专属 Runtime"""
        self.router.register_route(channel, dispatch_fn)

    def set_default_stream_runtime(self, dispatch_stream_fn) -> None:
        """设置默认 Runtime 的流式 dispatch 函数

        所有支持流式的通道适配器（如 CLI）会优先用此回调，
        逐个 yield StreamEvent 给适配器渲染。
        """
        self._default_stream_dispatch = dispatch_stream_fn
        # 同时挂到所有适配器
        for ch, adapter in self.adapters.items():
            try:
                adapter.register_stream_callback(self._make_stream_handler(ch))
            except Exception as e:
                logger.debug(f"通道 {ch} 不支持 stream_callback: {e}")
            # 给适配器注入命令/skill provider（用于自动补全）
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
                logger.debug(f"通道 {ch} 注入 provider 失败: {e}")

    def _make_stream_handler(self, channel: str):
        """生成给适配器使用的 stream handler，会自动做 session 解析、安全检查、命令短路"""
        async def handler(message):
            # 1. 安全检查
            decision = self.security.check(message)
            if not decision.allowed:
                from arh.core.stream_events import ErrorEvent
                yield ErrorEvent(message=f"安全拒绝: {decision.reason}", stage="security")
                return

            # 2. 会话解析
            session = self.session_store.resolve(message)

            # 2.5 通知 adapter 记下 session（供 /quit 时做 session reflection）
            try:
                adapter = self.adapters.get(channel)
                if adapter is not None:
                    # 仅 CLI 场景需要；其他通道可通过 hook 各自实现
                    setattr(adapter, "_last_session", session)
            except Exception:
                pass

            # 3. 命令短路
            cmd_match = self.router._match_command(message.content)
            if cmd_match is not None:
                from arh.core.stream_events import StreamStart, TextComplete, StreamEnd
                handler_fn, args = cmd_match
                yield StreamStart(session_id=session.session_id, user_query=message.content)
                try:
                    reply = await handler_fn(message, session, args)
                except Exception as e:
                    reply = f"命令执行失败: {e}"
                # 命令回复用 plain 格式 —— 避免 Markdown 渲染器折行挤压等宽表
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
            # 这里是双保险——防止 generator 自身被外部异常打断时，UI 至少
            # 能看到 ErrorEvent + StreamEnd 而不是空白回复
            try:
                async for ev in self._default_stream_dispatch(request):
                    yield ev
            except Exception as e:
                logger.error(
                    f"[Gateway] dispatch_stream 异常逃逸到 gateway 层: {e}",
                    exc_info=True,
                )
                from arh.core.stream_events import (
                    ErrorEvent as _EE, StreamEnd as _SE,
                )
                yield _EE(
                    message=f"派发失败: {type(e).__name__}: {e}",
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
        """初始化 Gateway：注册/实例化适配器"""
        logger.info("[Gateway] 初始化中...")

        adapter_registry.auto_discover()
        logger.info(f"[Gateway] 可用通道: {adapter_registry.list_channels()}")

        enabled_channels = self.config.gateway.enabled_channels
        for channel in enabled_channels:
            adapter_cls = adapter_registry.get(channel)
            if adapter_cls is None:
                logger.warning(f"[Gateway] 通道适配器未找到: {channel}")
                continue

            channel_config = self._get_channel_config(channel)
            try:
                adapter = adapter_cls(channel_config)
                await adapter.init()
                adapter.register_message_callback(self._on_adapter_message)
                self.adapters[channel] = adapter
                logger.info(f"[Gateway] 适配器就绪: {channel}")
            except Exception as e:
                logger.error(f"[Gateway] 适配器初始化失败: {channel}, 错误: {e}")

        logger.info(f"[Gateway] 已启用通道: {list(self.adapters.keys())}")

    async def start(self) -> None:
        """启动 Gateway：运行 API 服务 + 所有通道监听"""
        if self._running:
            logger.warning("[Gateway] 已在运行")
            return
        self._running = True
        logger.info("[Gateway] 启动中...")

        tasks: List[asyncio.Task] = []

        # 启动 FastAPI
        try:
            from arh.gateway.api import create_app
            import uvicorn

            api_app = create_app()
            host = self.config.gateway.host
            port = self.config.gateway.port
            cfg = uvicorn.Config(
                api_app, host=host, port=port,
                log_level="warning",   # 静默 "Started server process" 等 INFO 噪音
                access_log=False,      # 不打 HTTP 访问日志到控制台
            )
            self._api_server = uvicorn.Server(cfg)
            tasks.append(asyncio.create_task(self._api_server.serve()))
            logger.info(f"[Gateway] API 服务: http://{host}:{port}")
        except ImportError:
            logger.warning("[Gateway] uvicorn 未安装，API 服务跳过")
        except Exception as e:
            logger.error(f"[Gateway] API 服务启动失败: {e}")

        # 启动所有适配器
        for name, adapter in self.adapters.items():
            logger.info(f"[Gateway] 启动通道: {name}")
            tasks.append(asyncio.create_task(self._run_adapter(name, adapter)))

        if not tasks:
            logger.warning("[Gateway] 没有可用的服务通道")
            return

        await asyncio.gather(*tasks, return_exceptions=True)

    async def stop(self) -> None:
        """优雅停止"""
        if not self._running:
            return
        self._running = False
        logger.info("[Gateway] 停止中...")

        if self._api_server:
            self._api_server.should_exit = True

        for name, adapter in self.adapters.items():
            try:
                await adapter.stop_listening()
            except Exception as e:
                logger.error(f"[Gateway] 停止通道 {name} 失败: {e}")

        logger.info("[Gateway] 已停止")

    # ---- 内部辅助 ----

    async def _run_adapter(self, name: str, adapter: BaseAdapter) -> None:
        try:
            await adapter.start_listening()
        except Exception as e:
            logger.error(f"[Gateway] 通道 {name} 运行出错: {e}")

    async def _on_adapter_message(self, message: Any) -> Optional[str]:
        """适配器回调：归一化消息并通过 Router 分发"""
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
