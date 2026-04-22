"""
适配器注册与工厂

参考 AstrBot 的 get_adapter 工厂函数和 OpenClaw 的通道管理器，
实现适配器的注册、发现和动态加载。
"""

from typing import Dict, Optional, Type

from arh.core.logger import get_logger
from arh.gateway.base import BaseAdapter

logger = get_logger(__name__)


class AdapterRegistry:
    """适配器注册表

    管理所有已注册的适配器类，支持动态注册和获取。
    """

    def __init__(self):
        self._adapters: Dict[str, Type[BaseAdapter]] = {}

    def register(self, channel_name: str, adapter_cls: Type[BaseAdapter]) -> None:
        """注册适配器"""
        self._adapters[channel_name] = adapter_cls
        logger.debug(f"注册适配器: {channel_name}")

    def get(self, channel_name: str) -> Optional[Type[BaseAdapter]]:
        """获取适配器类"""
        return self._adapters.get(channel_name)

    def list_channels(self) -> list:
        """列出所有已注册的通道"""
        return list(self._adapters.keys())

    def auto_discover(self) -> None:
        """自动发现并注册内置适配器"""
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


# 全局适配器注册表
adapter_registry = AdapterRegistry()
