"""
适配器基础框架 - 组合式适配器设计

参考 OpenClaw 's ChannelPlugin 组合式interfaceand AstrBot 's Platform 基class，
将单一基classsplit为多个optional适配器interface，每个平台只需实现关心'sinterface。

核心设计：
- BaseAdapter: required实现's基class（initialization、生命周期）
- MessagingMixin: 消息标准化with路由（optional）
- OutboundMixin: 出站消息send（optional）
- StreamingMixin: 流式消息output（optional）
- GroupMixin: 群组策略（optional）
- SecurityMixin: 安全with白名单（optional）
- WebhookMixin: Webhook 回调（optional）

通道能力通ed capabilities 声明式description。
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Coroutine, Dict, List, Optional, Protocol, Type, runtime_checkable

from arh.core.logger import get_logger
from arh.gateway.message_components import MessageChain

logger = get_logger(__name__)

AsyncCallback = Callable[..., Coroutine[Any, Any, None]]


# ---- 通道能力声明 ----

class ChatType(str, Enum):
    DM = "dm"
    GROUP = "group"
    CHANNEL = "channel"


@dataclass
class ChannelCapabilities:
    """通道能力声明 (reference OpenClaw 's ChannelCapabilities）"""
    chat_types: List[ChatType] = field(default_factory=lambda: [ChatType.DM])
    streaming: bool = False
    reactions: bool = False
    media: bool = False
    markdown: bool = True
    threading: bool = False
    native_commands: bool = False
    webhook: bool = False


# ---- 统一消息format ----

@dataclass
class UnifiedMessage:
    """统一消息format (reference AstrBot 's AstrBotMessage）"""
    channel: str = ""                   # 来源通道
    user_id: str = ""                   # 用户 ID
    chat_id: str = ""                   # 会话 ID
    content: str = ""                   # 消息文本内容
    raw: Dict[str, Any] = field(default_factory=dict)  # 平台原始消息
    is_group: bool = False              # isnot群聊
    timestamp: float = 0.0              # time戳
    message_id: str = ""                # 消息 ID
    reply_to: str = ""                  # 回复's消息 ID
    media_urls: List[str] = field(default_factory=list)  # 媒体 URL
    message_chain: Optional[MessageChain] = None  # parse后's消息链
    at_user_ids: List[str] = field(default_factory=list)  # @谁
    is_reply_to_bot: bool = False       # isnot回复机器人消息
    wake_prefix: str = ""               # 匹配to'swake前缀
    auth_token: str = ""                 # 认证 Token（API/通道传入）
    auth_password: str = ""              # 认证password（API/通道传入）

    @property
    def unified_msg_origin(self) -> str:
        """统一消息来源标识 (reference AstrBot 's umo）"""
        msg_type = "GROUP" if self.is_group else "DM"
        return f"{self.channel}:{msg_type}:{self.chat_id}"


# ---- 适配器基class（required实现） ----

class BaseAdapter(ABC):
    """适配器基class

    所有平台适配器required继承此class。
    只定义生命周期管理，消息收发由 Mixin 扩展。

    参考 OpenClaw 's ChannelPlugin 组合式设计：
    基class提供骨架，具体能力通ed Mixin 按需组合。
    """

    channel_name: str = "base"

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.message_callback: Optional[AsyncCallback] = None
        self.stream_callback: Optional[Callable] = None  # async (msg) → AsyncIterator[StreamEvent]
        self._running = False
        self._status = AdapterStatus.PENDING

    @property
    @abstractmethod
    def capabilities(self) -> ChannelCapabilities:
        """声明通道能力"""
        pass

    @abstractmethod
    async def init(self) -> None:
        """initialization适配器（如connect平台、verifyconfig）"""
        pass

    @abstractmethod
    async def start_listening(self) -> None:
        """start监听消息（async阻塞）"""
        pass

    @abstractmethod
    async def stop_listening(self) -> None:
        """stop监听消息"""
        pass

    def register_message_callback(self, callback: AsyncCallback) -> None:
        """注册消息回调function（非流式）"""
        self.message_callback = callback

    def register_stream_callback(self, callback: Callable) -> None:
        """注册流式消息回调function

        callback sign：async (UnifiedMessage) → AsyncIterator[StreamEvent]
        """
        self.stream_callback = callback

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def status(self) -> "AdapterStatus":
        return self._status

    def commit_event(self, message: UnifiedMessage) -> None:
        """提交消息to事件queue"""
        if self.message_callback:
            import asyncio
            asyncio.get_event_loop().create_task(self.message_callback(message))


# ---- 适配器status ----

class AdapterStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    ERROR = "error"
    STOPPED = "stopped"


# ---- optional适配器interface（Mixin / Protocol） ----

class OutboundMixin:
    """出站消息适配器（optional）

    实现此interface's适配器support主动send消息。
    """

    async def send_message(self, chat_id: str, content: str, **kwargs) -> None:
        """send文本消息"""
        raise NotImplementedError

    async def send_media(self, chat_id: str, media_url: str, caption: str = "") -> None:
        """send媒体消息"""
        raise NotImplementedError

    async def send_formatted(self, chat_id: str, content: str, format: str = "markdown") -> None:
        """sendformat化消息（如 Markdown）"""
        # 默认降级为纯文本
        await self.send_message(chat_id, content)


class StreamingMixin:
    """流式消息适配器（optional）

    实现此interface's适配器support流式output（如 LLM 逐字generate）。
    """

    async def send_streaming_start(self, chat_id: str) -> str:
        """start流式消息，return消息 ID"""
        return ""

    async def send_streaming_chunk(self, chat_id: str, message_id: str, chunk: str) -> None:
        """send流式消息片段"""
        pass

    async def send_streaming_end(self, chat_id: str, message_id: str, full_text: str) -> None:
        """end流式消息"""
        pass


class GroupMixin:
    """群组策略适配器（optional）

    实现此interface's适配器support群组管理。
    参考 OpenClaw 's ChannelGroupAdapter。
    """

    def require_mention(self, message: UnifiedMessage) -> bool:
        """群组中isnot需要 @提及才response"""
        return True

    def get_group_intro_hint(self, message: UnifiedMessage) -> str:
        """群组加入时's介绍提示"""
        return ""


class SecurityMixin:
    """安全策略适配器（optional）

    实现此interface's适配器support白名单and安全check。
    参考 OpenClaw 's ChannelSecurityAdapter。
    """

    def check_dm_allowed(self, user_id: str) -> bool:
        """check DM isnot允许"""
        return True

    def check_group_allowed(self, group_id: str) -> bool:
        """check群组isnot允许"""
        return True


class WebhookMixin:
    """Webhook 回调适配器（optional）

    实现此interface's适配器support Webhook mode。
    参考 AstrBot 's unified_webhook 机制。
    """

    async def handle_webhook(self, request: Any) -> Any:
        """process Webhook request"""
        raise NotImplementedError


class MessageNormalizeMixin:
    """消息标准化适配器（optional）

    实现此interface's适配器可自定义消息标准化逻辑。
    参考 OpenClaw 's ChannelMessagingAdapter。
    """

    def normalize_message(self, raw_message: Dict[str, Any]) -> UnifiedMessage:
        """将平台原始消息转换为统一format"""
        return UnifiedMessage(
            channel=getattr(self, "channel_name", "unknown"),
            user_id=str(raw_message.get("user_id", "")),
            chat_id=str(raw_message.get("chat_id", "")),
            content=str(raw_message.get("content", "")),
            raw=raw_message,
            is_group=raw_message.get("is_group", False),
            timestamp=raw_message.get("timestamp", 0),
            message_id=str(raw_message.get("message_id", "")),
            reply_to=str(raw_message.get("reply_to", "")),
            media_urls=raw_message.get("media_urls", []),
            at_user_ids=raw_message.get("at_user_ids", []),
            is_reply_to_bot=raw_message.get("is_reply_to_bot", False),
            wake_prefix=raw_message.get("wake_prefix", ""),
        )
