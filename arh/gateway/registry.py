"""
通道注册table（原 AdapterRegistry，重命名为 ChannelRegistry 以align OpenClaw 术语）

参考 OpenClaw 's ChannelRegistry 设计，
实现通道适配器's注册、发现anddynamicload。

保留 AdapterRegistry 别名以向后兼容。
"""

from typing import Dict, Optional, Type

from arh.core.logger import get_logger
from arh.gateway.base import BaseAdapter

logger = get_logger(__name__)


class ChannelRegistry:
    """通道注册table

    管理所有已注册's通道适配器class，supportdynamic注册andget。
    """

    def __init__(self):
        self._adapters: Dict[str, Type[BaseAdapter]] = {}

    def register(self, channel_name: str, adapter_cls: Type[BaseAdapter]) -> None:
        """注册通道适配器"""
        self._adapters[channel_name] = adapter_cls
        logger.debug(f"注册通道: {channel_name}")

    def get(self, channel_name: str) -> Optional[Type[BaseAdapter]]:
        """get通道适配器class"""
        return self._adapters.get(channel_name)

    def list_channels(self) -> list:
        """column出所有已注册's通道"""
        return list(self._adapters.keys())

    def auto_discover(self) -> None:
        """自动发现并注册内置通道适配器"""
        try:
            from arh.gateway.cli.adapter import CLIAdapter
            self.register("cli", CLIAdapter)
        except ImportError:
            pass

        try:
            from arh.gateway.telegram.adapter import TelegramAdapter
            self.register("telegram", TelegramAdapter)
        except ImportError:
            pass

        try:
            from arh.gateway.feishu.adapter import FeishuAdapter
            self.register("feishu", FeishuAdapter)
        except ImportError:
            pass

        try:
            from arh.gateway.wechat.adapter import WechatAdapter
            self.register("wechat", WechatAdapter)
        except ImportError:
            pass


# global通道注册table
channel_registry = ChannelRegistry()

# 向后兼容别名
AdapterRegistry = ChannelRegistry
adapter_registry = channel_registry
