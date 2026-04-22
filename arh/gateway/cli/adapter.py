"""
CLI 交互适配器

提供命令行交互方式，作为最基础的消息通道。
"""

import asyncio
from typing import Any, Dict

from arh.gateway.base import (
    BaseAdapter,
    ChannelCapabilities,
    ChatType,
    OutboundMixin,
    StreamingMixin,
    UnifiedMessage,
)
from arh.core.logger import get_logger

logger = get_logger(__name__)


class CLIAdapter(BaseAdapter, OutboundMixin, StreamingMixin):
    """命令行交互适配器

    实现了 OutboundMixin 和 StreamingMixin，
    支持 Markdown 格式输出和流式显示。
    """

    channel_name = "cli"

    @property
    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            chat_types=[ChatType.DM],
            streaming=True,
            markdown=True,
        )

    async def init(self) -> None:
        logger.info("CLI 适配器初始化完成")

    async def start_listening(self) -> None:
        """从标准输入读取消息"""
        self._running = True
        self._status = AdapterStatus.RUNNING if hasattr(self, '_status') else None
        logger.info("CLI 适配器开始监听（输入消息并回车发送，输入 /quit 退出）")

        loop = asyncio.get_event_loop()
        while self._running:
            try:
                line = await loop.run_in_executor(None, lambda: input("ARH> ").strip())
                if not line:
                    continue
                if line == "/quit":
                    logger.info("退出 CLI 模式")
                    self._running = False
                    break

                message = self.normalize_message({
                    "user_id": "cli_user",
                    "chat_id": "cli_session",
                    "content": line,
                    "message_id": str(id(line)),
                    "is_group": False,
                    "timestamp": loop.time(),
                })

                if self.message_callback:
                    reply = await self.message_callback(message)
                    if reply:
                        print(f"\n{reply}\n")

            except (EOFError, KeyboardInterrupt):
                self._running = False
                break

    async def stop_listening(self) -> None:
        self._running = False
        logger.info("CLI 适配器已停止监听")

    async def send_message(self, chat_id: str, content: str, **kwargs) -> None:
        print(f"\n{content}\n")

    async def send_formatted(self, chat_id: str, content: str, format: str = "markdown") -> None:
        """CLI 直接输出（终端支持 Markdown 渲染由 rich 等处理）"""
        print(f"\n{content}\n")

    async def send_streaming_start(self, chat_id: str) -> str:
        print("\n", end="", flush=True)
        return "cli_stream"

    async def send_streaming_chunk(self, chat_id: str, message_id: str, chunk: str) -> None:
        print(chunk, end="", flush=True)

    async def send_streaming_end(self, chat_id: str, message_id: str, full_text: str) -> None:
        print("\n")
