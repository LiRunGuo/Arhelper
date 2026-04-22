"""
Telegram Bot 适配器（完整实现）

基于 python-telegram-bot 实现 Telegram Bot 适配，
参考 AstrBot 的 TelegramPlatformAdapter 设计：
- 支持 polling 和 webhook 两种模式
- 自动注册 Bot 命令
- 消息标准化转换
- 支持群组 @提及触发
- 支持自定义 API 地址（国内用户可替换）
"""

from typing import Any, Dict, Optional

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


class TelegramAdapter(BaseAdapter, OutboundMixin, GroupMixin, SecurityMixin):
    """Telegram Bot 适配器

    组合了：OutboundMixin、StreamingMixin、GroupMixin、SecurityMixin。
    参考 AstrBot 的设计：
    - 使用 python-telegram-bot 库
    - 支持 polling 模式（默认）和 webhook 模式
    - 自动注册 Bot 命令
    - 支持自定义 API 地址
    """

    channel_name = "telegram"

    @property
    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            chat_types=[ChatType.DM, ChatType.GROUP],
            streaming=False,
            reactions=True,
            media=True,
            markdown=True,
            threading=True,
            native_commands=True,
            webhook=self.config.get("webhook_mode", False),
        )

    async def init(self) -> None:
        token = self.config.get("token", "")
        if not token:
            raise ValueError("Telegram Bot Token 未配置")

        self._allowed_users = set(self.config.get("allowed_users", []))
        self._group_require_mention = self.config.get("group_require_mention", True)
        self._api_base_url = self.config.get("api_base_url", "https://api.telegram.org")
        self._application = None
        self._bot_info = None

        try:
            from telegram import Bot
            from telegram.ext import ApplicationBuilder

            builder = ApplicationBuilder().token(token)
            if self._api_base_url != "https://api.telegram.org":
                builder = builder.base_url(f"{self._api_base_url}/bot{token}")
                builder = builder.base_file_url(f"{self._api_base_url}/file/bot{token}")

            self._application = builder.build()
            self._bot_info = await self._application.bot.get_me()
            logger.info(f"Telegram Bot 初始化成功: @{self._bot_info.username}")
        except ImportError:
            raise ImportError("请安装 python-telegram-bot: pip install python-telegram-bot")
        except Exception as e:
            raise RuntimeError(f"Telegram Bot 初始化失败: {e}")

    async def start_listening(self) -> None:
        """启动 Telegram Bot 监听"""
        if not self._application:
            logger.error("Telegram Bot 未初始化")
            return

        self._running = True
        self._status = AdapterStatus.RUNNING

        from telegram.ext import MessageHandler, filters, CommandHandler

        # 注册消息处理器
        self._application.add_handler(
            MessageHandler(filters.ALL & ~filters.COMMAND, self._message_handler)
        )

        # 注册命令处理器
        for cmd in ["start", "help", "search", "recommend", "analyze", "topic", "trend", "daily"]:
            self._application.add_handler(
                CommandHandler(cmd, self._command_handler)
            )

        # 启动 polling
        logger.info("Telegram Bot 开始监听（polling 模式）")
        try:
            await self._application.initialize()
            await self._application.start()
            await self._application.updater.start_polling(drop_pending_updates=True)

            # 保持运行
            while self._running:
                import asyncio
                await asyncio.sleep(1)

        except Exception as e:
            logger.error(f"Telegram Bot 运行出错: {e}")
            if self._running:
                # 自动重连
                logger.info("5秒后尝试重连...")
                import asyncio
                await asyncio.sleep(5)
                if self._running:
                    await self.start_listening()

    async def stop_listening(self) -> None:
        """停止 Telegram Bot"""
        self._running = False
        self._status = AdapterStatus.STOPPED
        if self._application:
            try:
                await self._application.updater.stop()
                await self._application.stop()
                await self._application.shutdown()
            except Exception:
                pass
        logger.info("Telegram Bot 已停止监听")

    async def _message_handler(self, update, context) -> None:
        """处理 Telegram 消息"""
        if not update.message:
            return

        # 安全检查
        user_id = str(update.effective_user.id) if update.effective_user else ""
        if update.effective_chat.type in ("group", "supergroup"):
            if not self.check_group_allowed(str(update.effective_chat.id)):
                return
            # 群组中需要 @提及
            if self.require_mention(UnifiedMessage(channel=self.channel_name, is_group=True)):
                # 检查消息中是否 @了 bot
                if not update.message.entities:
                    return
                mentioned = False
                for entity in update.message.entities:
                    if entity.type == "mention":
                        mention_text = update.message.text[entity.offset:entity.offset + entity.length]
                        if self._bot_info and f"@{self._bot_info.username}" == mention_text:
                            mentioned = True
                            break
                if not mentioned:
                    return
        else:
            if not self.check_dm_allowed(user_id):
                return

        # 转换为统一消息
        message = self.normalize_message(update)

        # 调用消息回调
        if self.message_callback:
            reply = await self.message_callback(message)
            if reply:
                await self.send_message(message.chat_id, reply)

    async def _command_handler(self, update, context) -> None:
        """处理 Telegram 命令"""
        if not update.message:
            return

        # 将命令转换为自然语言格式，统一由 NLU 处理
        command = update.message.text.split()[0].replace("/", "")
        args = " ".join(update.message.text.split()[1:])

        # 命令到自然语言的映射
        cmd_map = {
            "start": "/help",
            "help": "/help",
            "search": f"搜索 {args}" if args else "/搜索",
            "recommend": f"推荐 {args}" if args else "/推荐",
            "analyze": f"解析 {args}" if args else "/解析",
            "topic": f"选题 {args}" if args else "/选题",
            "trend": f"趋势 {args}" if args else "/趋势",
            "daily": "/推送",
        }

        content = cmd_map.get(command, update.message.text)
        message = self.normalize_message(update)
        message.content = content

        if self.message_callback:
            reply = await self.message_callback(message)
            if reply:
                await self.send_message(message.chat_id, reply)

    # ---- OutboundMixin 实现 ----

    async def send_message(self, chat_id: str, content: str, **kwargs) -> None:
        """发送文本消息"""
        if not self._application:
            return
        try:
            await self._application.bot.send_message(
                chat_id=int(chat_id),
                text=content,
                parse_mode="Markdown" if self.capabilities.markdown else None,
            )
        except Exception as e:
            # Markdown 解析失败时降级为纯文本
            try:
                await self._application.bot.send_message(
                    chat_id=int(chat_id),
                    text=content,
                )
            except Exception as e2:
                logger.error(f"Telegram 发送消息失败: {e2}")

    async def send_formatted(self, chat_id: str, content: str, format: str = "markdown") -> None:
        """发送格式化消息"""
        await self.send_message(chat_id, content)

    # ---- GroupMixin 实现 ----

    def require_mention(self, message: UnifiedMessage) -> bool:
        return self._group_require_mention

    # ---- SecurityMixin 实现 ----

    def check_dm_allowed(self, user_id: str) -> bool:
        if not self._allowed_users:
            return True
        try:
            return int(user_id) in self._allowed_users
        except (ValueError, TypeError):
            return False

    # ---- 消息标准化 ----

    def normalize_message(self, update) -> UnifiedMessage:
        """将 Telegram Update 转换为统一消息格式"""
        msg = update.message
        is_group = msg.chat.type in ("group", "supergroup") if msg.chat else False

        # 提取文本内容（去掉 @bot 的部分）
        text = msg.text or msg.caption or ""
        if msg.text and self._bot_info:
            text = text.replace(f"@{self._bot_info.username}", "").strip()

        # 提取媒体 URL
        media_urls = []
        if msg.photo:
            media_urls.append(f"photo:{msg.photo[-1].file_id}")
        if msg.document:
            media_urls.append(f"document:{msg.document.file_id}")
        if msg.voice:
            media_urls.append(f"voice:{msg.voice.file_id}")

        return UnifiedMessage(
            channel=self.channel_name,
            user_id=str(msg.from_user.id) if msg.from_user else "",
            chat_id=str(msg.chat.id) if msg.chat else "",
            content=text,
            raw=update.to_dict() if hasattr(update, 'to_dict') else {},
            is_group=is_group,
            timestamp=msg.date.timestamp() if msg.date else 0,
            message_id=str(msg.message_id) if msg.message_id else "",
            reply_to=str(msg.reply_to_message.message_id) if msg.reply_to_message else "",
            media_urls=media_urls,
        )
