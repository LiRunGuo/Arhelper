"""
微信适配器

基于微信公众号/企业微信 API 实现微信适配，
支持菜单配置和图文消息推送。

参考 AstrBot 的微信适配器和 OpenClaw 的通道设计。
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

    组合了：OutboundMixin（发送消息）、WebhookMixin（Webhook 回调）。
    微信不支持群组，不支持流式。
    """

    channel_name = "wechat"

    @property
    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            chat_types=[ChatType.DM],
            streaming=False,
            media=True,
            markdown=False,  # 微信不支持 Markdown
            webhook=True,
        )

    async def init(self) -> None:
        app_id = self.config.get("app_id", "")
        app_secret = self.config.get("app_secret", "")
        if not app_id or not app_secret:
            raise ValueError("微信公众号 AppID 或 AppSecret 未配置")
        logger.info("微信适配器初始化完成")

    async def start_listening(self) -> None:
        self._running = True
        self._status = AdapterStatus.RUNNING
        logger.info("微信适配器开始监听")

    async def stop_listening(self) -> None:
        self._running = False
        self._status = AdapterStatus.STOPPED
        logger.info("微信适配器已停止监听")

    async def send_message(self, chat_id: str, content: str, **kwargs) -> None:
        logger.debug(f"微信发送消息到 {chat_id}: {content[:50]}...")

    async def handle_webhook(self, request: Any) -> Any:
        """处理微信公众号 Webhook 请求"""
        # TODO: 解析 XML 消息体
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
