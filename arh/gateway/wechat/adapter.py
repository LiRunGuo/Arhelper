"""
微信适配器

基于微信公众号/企业微信 API 实现微信适配，
support菜单configand图文消息推送。

参考 AstrBot 's微信适配器and OpenClaw 's通道设计。
"""

from typing import Any, Dict

from arh.gateway.base import (
    BaseAdapter,
    ChannelCapabilities,
    ChatType,
    OutboundMixin,
    WebhookMixin,
    UnifiedMessage,
    AdapterStatus,
)
from arh.core.logger import get_logger

logger = get_logger(__name__)


class WechatAdapter(BaseAdapter, OutboundMixin, WebhookMixin):
    """微信公众号/企业微信适配器

    组合：OutboundMixin（send消息）、WebhookMixin（Webhook 回调）。
    微信notsupport群组，notsupport流式。
    """

    channel_name = "wechat"

    @property
    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            chat_types=[ChatType.DM],
            streaming=False,
            media=True,
            markdown=False,  # 微信notsupport Markdown
            webhook=True,
        )

    async def init(self) -> None:
        app_id = self.config.get("app_id", "")
        app_secret = self.config.get("app_secret", "")
        if not app_id or not app_secret:
            raise ValueError("微信公众号 AppID or AppSecret 未config")
        logger.info("微信适配器initializationcomplete")

    async def start_listening(self) -> None:
        self._running = True
        self._status = AdapterStatus.RUNNING
        logger.info("微信适配器start监听")

    async def stop_listening(self) -> None:
        self._running = False
        self._status = AdapterStatus.STOPPED
        logger.info("微信适配器已stop监听")

    async def send_message(self, chat_id: str, content: str, **kwargs) -> None:
        logger.debug(f"微信send消息to {chat_id}: {content[:50]}...")

    async def handle_webhook(self, request: Any) -> Any:
        """process微信公众号 Webhook request"""
        # TODO: parse XML 消息体
        pass

    def normalize_message(self, raw: Dict[str, Any]) -> UnifiedMessage:
        return UnifiedMessage(
            channel=self.channel_name,
            user_id=str(raw.get("FromUserName", "")),
            chat_id=str(raw.get("FromUserName", "")),
            content=str(raw.get("Content", "")),
            raw=raw,
            is_group=False,
            timestamp=0,
            message_id=str(raw.get("MsgId", "")),
        )
