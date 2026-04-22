"""
飞书适配器

基于飞书开放平台 API/SDK 实现飞书机器人适配，
支持群聊/私聊交互、富文本推送和卡片消息。

参考 AstrBot 的 LarkPlatformAdapter 和 OpenClaw 的通道设计。
"""

from typing import Any, Dict

from arh.gateway.base import (
    BaseAdapter,
    ChannelCapabilities,
    ChatType,
    GroupMixin,
    OutboundMixin,
    SecurityMixin,
    UnifiedMessage,
    AdapterStatus,
)
from arh.core.logger import get_logger

logger = get_logger(__name__)


class FeishuAdapter(BaseAdapter, OutboundMixin, GroupMixin, SecurityMixin):
    """飞书机器人适配器

    组合了：OutboundMixin（发送消息）、GroupMixin（群组策略）、SecurityMixin（安全检查）。
    """

    channel_name = "feishu"

    @property
    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            chat_types=[ChatType.DM, ChatType.GROUP],
            streaming=False,
            reactions=True,
            media=True,
            markdown=True,
            native_commands=True,
            webhook=True,
        )

    async def init(self) -> None:
        app_id = self.config.get("app_id", "")
        app_secret = self.config.get("app_secret", "")
        if not app_id or not app_secret:
            raise ValueError("飞书应用 ID 或密钥未配置")
        # TODO: 初始化飞书 SDK Client
        logger.info("飞书适配器初始化完成")

    async def start_listening(self) -> None:
        self._running = True
        self._status = AdapterStatus.RUNNING
        # TODO: 启动飞书事件订阅监听
        logger.info("飞书适配器开始监听")

    async def stop_listening(self) -> None:
        self._running = False
        self._status = AdapterStatus.STOPPED
        logger.info("飞书适配器已停止监听")

    async def send_message(self, chat_id: str, content: str, **kwargs) -> None:
        # TODO: 通过飞书 API 发送消息
        logger.debug(f"飞书发送消息到 {chat_id}: {content[:50]}...")

    def require_mention(self, message: UnifiedMessage) -> bool:
        return self.config.get("group_require_mention", False)

    def normalize_message(self, raw: Dict[str, Any]) -> UnifiedMessage:
        return UnifiedMessage(
            channel=self.channel_name,
            user_id=str(raw.get("sender", {}).get("sender_id", {}).get("open_id", "")),
            chat_id=str(raw.get("message", {}).get("chat_id", "")),
            content=raw.get("message", {}).get("content", ""),
            raw=raw,
            is_group=raw.get("message", {}).get("chat_type") == "group",
            timestamp=0,
            message_id=str(raw.get("message", {}).get("message_id", "")),
        )
