"""
飞书适配器

基于飞书开放平台 API/SDK 实现飞书机器人适配，
support群聊/私聊交互、富文本推送and卡片消息。

参考 AstrBot 's LarkPlatformAdapter and OpenClaw 's通道设计。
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

    组合：OutboundMixin（send消息）、GroupMixin（群组策略）、SecurityMixin（安全check）。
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
            raise ValueError("飞书应用 ID orkey未config")
        # TODO: initialization飞书 SDK Client
        logger.info("飞书适配器initializationcomplete")

    async def start_listening(self) -> None:
        self._running = True
        self._status = AdapterStatus.RUNNING
        # TODO: start飞书事件订阅监听
        logger.info("飞书适配器start监听")

    async def stop_listening(self) -> None:
        self._running = False
        self._status = AdapterStatus.STOPPED
        logger.info("飞书适配器已stop监听")

    async def send_message(self, chat_id: str, content: str, **kwargs) -> None:
        # TODO: 通ed飞书 API send消息
        logger.debug(f"飞书send消息to {chat_id}: {content[:50]}...")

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
