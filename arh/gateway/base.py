"""
适配器基础框架 - 组合式适配器设计

参考 OpenClaw 的 ChannelPlugin 组合式接口和 AstrBot 的 Platform 基类，
将单一基类拆分为多个可选适配器接口，每个平台只需实现关心的接口。

核心设计：
- BaseAdapter: 必须实现的基类（初始化、生命周期）
- MessagingMixin: 消息标准化与路由（可选）
- OutboundMixin: 出站消息发送（可选）
- StreamingMixin: 流式消息输出（可选）
- GroupMixin: 群组策略（可选）
- SecurityMixin: 安全与白名单（可选）
- WebhookMixin: Webhook 回调（可选）

通道能力通过 capabilities 声明式描述。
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
    """通道能力声明（参考 OpenClaw 的 ChannelCapabilities）"""
    chat_types: List[ChatType] = field(default_factory=lambda: [ChatType.DM])
    streaming: bool = False
    reactions: bool = False
    media: bool = False
    markdown: bool = True
    threading: bool = False
    native_commands: bool = False
    webhook: bool = False


# ---- 统一消息格式 ----

@dataclass
class UnifiedMessage:
    """统一消息格式（参考 AstrBot 的 AstrBotMessage）"""
    channel: str = ""                   # 来源通道
    user_id: str = ""                   # 用户 ID
    chat_id: str = ""                   # 会话 ID
    content: str = ""                   # 消息文本内容
    raw: Dict[str, Any] = field(default_factory=dict)  # 平台原始消息
    is_group: bool = False              # 是否群聊
    timestamp: float = 0.0              # 时间戳
    message_id: str = ""                # 消息 ID
    reply_to: str = ""                  # 回复的消息 ID
    media_urls: List[str] = field(default_factory=list)  # 媒体 URL
    message_chain: Optional[MessageChain] = None  # 解析后的消息链
    at_user_ids: List[str] = field(default_factory=list)  # @了谁
    is_reply_to_bot: bool = False       # 是否回复机器人消息
    wake_prefix: str = ""               # 匹配到的唤醒前缀
    auth_token: str = ""                 # 认证 Token（API/通道传入）
    auth_password: str = ""              # 认证密码（API/通道传入）

    @property
    def unified_msg_origin(self) -> str:
        """统一消息来源标识（参考 AstrBot 的 umo）"""
        msg_type = "GROUP" if self.is_group else "DM"
        return f"{self.channel}:{msg_type}:{self.chat_id}"


# ---- 适配器基类（必须实现） ----

class BaseAdapter(ABC):
    """适配器基类

    所有平台适配器必须继承此类。
    只定义生命周期管理，消息收发由 Mixin 扩展。

    参考 OpenClaw 的 ChannelPlugin 组合式设计：
    基类提供骨架，具体能力通过 Mixin 按需组合。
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
        """初始化适配器（如连接平台、验证配置）"""
        pass

    @abstractmethod
    async def start_listening(self) -> None:
        """开始监听消息（异步阻塞）"""
        pass

    @abstractmethod
    async def stop_listening(self) -> None:
        """停止监听消息"""
        pass

    def register_message_callback(self, callback: AsyncCallback) -> None:
        """注册消息回调函数（非流式）"""
        self.message_callback = callback

    def register_stream_callback(self, callback: Callable) -> None:
        """注册流式消息回调函数

        callback 签名：async (UnifiedMessage) → AsyncIterator[StreamEvent]
        """
        self.stream_callback = callback

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def status(self) -> "AdapterStatus":
        return self._status

    def commit_event(self, message: UnifiedMessage) -> None:
        """提交消息到事件队列"""
        if self.message_callback:
            import asyncio
            asyncio.get_event_loop().create_task(self.message_callback(message))


# ---- 适配器状态 ----

class AdapterStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    ERROR = "error"
    STOPPED = "stopped"


# ---- 可选适配器接口（Mixin / Protocol） ----

class OutboundMixin:
    """出站消息适配器（可选）

    实现此接口的适配器支持主动发送消息。
    """

    async def send_message(self, chat_id: str, content: str, **kwargs) -> None:
        """发送文本消息"""
        raise NotImplementedError

    async def send_media(self, chat_id: str, media_url: str, caption: str = "") -> None:
        """发送媒体消息"""
        raise NotImplementedError

    async def send_formatted(self, chat_id: str, content: str, format: str = "markdown") -> None:
        """发送格式化消息（如 Markdown）"""
        # 默认降级为纯文本
        await self.send_message(chat_id, content)


class StreamingMixin:
    """流式消息适配器（可选）

    实现此接口的适配器支持流式输出（如 LLM 逐字生成）。
    """

    async def send_streaming_start(self, chat_id: str) -> str:
        """开始流式消息，返回消息 ID"""
        return ""

    async def send_streaming_chunk(self, chat_id: str, message_id: str, chunk: str) -> None:
        """发送流式消息片段"""
        pass

    async def send_streaming_end(self, chat_id: str, message_id: str, full_text: str) -> None:
        """结束流式消息"""
        pass


class GroupMixin:
    """群组策略适配器（可选）

    实现此接口的适配器支持群组管理。
    参考 OpenClaw 的 ChannelGroupAdapter。
    """

    def require_mention(self, message: UnifiedMessage) -> bool:
        """群组中是否需要 @提及才响应"""
        return True

    def get_group_intro_hint(self, message: UnifiedMessage) -> str:
        """群组加入时的介绍提示"""
        return ""


class SecurityMixin:
    """安全策略适配器（可选）

    实现此接口的适配器支持白名单和安全检查。
    参考 OpenClaw 的 ChannelSecurityAdapter。
    """

    def check_dm_allowed(self, user_id: str) -> bool:
        """检查 DM 是否允许"""
        return True

    def check_group_allowed(self, group_id: str) -> bool:
        """检查群组是否允许"""
        return True


class WebhookMixin:
    """Webhook 回调适配器（可选）

    实现此接口的适配器支持 Webhook 模式。
    参考 AstrBot 的 unified_webhook 机制。
    """

    async def handle_webhook(self, request: Any) -> Any:
        """处理 Webhook 请求"""
        raise NotImplementedError


class MessageNormalizeMixin:
    """消息标准化适配器（可选）

    实现此接口的适配器可自定义消息标准化逻辑。
    参考 OpenClaw 的 ChannelMessagingAdapter。
    """

    def normalize_message(self, raw_message: Dict[str, Any]) -> UnifiedMessage:
        """将平台原始消息转换为统一格式"""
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
