"""
插件化基础框架

参考 AstrBot 的 BasePlugin/PluginLoader 和 OpenClaw 的 Skills 系统，
实现插件的动态加载、卸载、生命周期管理和消息分发。
"""

import importlib
import os
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Type

from arh.core.config import get_config
from arh.core.events import event_bus
from arh.core.logger import get_logger

logger = get_logger(__name__)


class BasePlugin(ABC):
    """插件基类

    所有插件必须继承此类，实现生命周期方法。
    参考 AstrBot 的 BasePlugin 设计，同时增加事件订阅能力。
    """

    # 插件元信息
    name: str = "base_plugin"
    description: str = "基础插件基类"
    author: str = "Unknown"
    version: str = "1.0.0"

    def __init__(self):
        self._event_subscriptions: List[tuple] = []

    @abstractmethod
    async def on_load(self) -> None:
        """插件加载时执行"""
        pass

    @abstractmethod
    async def on_unload(self) -> None:
        """插件卸载时执行"""
        pass

    async def on_message(self, message: Dict[str, Any]) -> Optional[str]:
        """收到消息时执行（可重写）

        Args:
            message: 统一格式的消息字典

        Returns:
            若返回字符串，作为回复发送；若返回 None，不回复
        """
        return None

    def subscribe_event(self, event_type: str, callback) -> None:
        """订阅事件总线事件"""
        event_bus.subscribe(event_type, callback)
        self._event_subscriptions.append((event_type, callback))

    def _cleanup_events(self) -> None:
        """清理事件订阅"""
        for event_type, callback in self._event_subscriptions:
            event_bus.unsubscribe(event_type, callback)
        self._event_subscriptions.clear()


class PluginLoader:
    """插件加载器

    负责插件的发现、加载、卸载和消息分发。
    支持多目录加载和插件过滤。
    """

    def __init__(self):
        self.plugins: Dict[str, BasePlugin] = {}

    async def load_plugins(
        self,
        plugin_dirs: Optional[List[str]] = None,
    ) -> None:
        """加载指定目录下的所有插件

        Args:
            plugin_dirs: 插件目录列表，默认为 [arh/plugins]
        """
        config = get_config()
        if plugin_dirs is None:
            plugin_dirs = [os.path.join(os.path.dirname(os.path.dirname(__file__)), "plugins")]
            plugin_dirs.extend(config.plugin.extra_dirs)

        disabled = set(config.plugin.disabled)

        for plugin_dir in plugin_dirs:
            if not os.path.isdir(plugin_dir):
                logger.warning(f"插件目录不存在: {plugin_dir}")
                continue

            for item in os.listdir(plugin_dir):
                item_path = os.path.join(plugin_dir, item)
                # 支持单文件插件和目录插件
                if os.path.isfile(item_path) and item.endswith(".py") and not item.startswith("_"):
                    await self._load_plugin_module(item_path, disabled)
                elif os.path.isdir(item_path) and not item.startswith("_"):
                    # 目录插件：查找 plugin.py、__init__.py 或与目录同名的 .py
                    plugin_file = os.path.join(item_path, "plugin.py")
                    init_file = os.path.join(item_path, "__init__.py")
                    main_file = os.path.join(item_path, f"{item}.py")
                    if os.path.exists(plugin_file):
                        await self._load_plugin_module(plugin_file, disabled)
                    elif os.path.exists(init_file):
                        await self._load_plugin_module(init_file, disabled)
                    elif os.path.exists(main_file):
                        await self._load_plugin_module(main_file, disabled)

    async def _load_plugin_module(self, file_path: str, disabled: set) -> None:
        """加载单个插件模块"""
        try:
            spec = importlib.util.spec_from_file_location(
                f"arh_plugin_{os.path.basename(file_path)}", file_path
            )
            if spec is None or spec.loader is None:
                return
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)

            for attr_name in dir(module):
                attr = getattr(module, attr_name)
                if (
                    isinstance(attr, type)
                    and issubclass(attr, BasePlugin)
                    and attr is not BasePlugin
                ):
                    instance = attr()
                    plugin_name = instance.name

                    if plugin_name in disabled:
                        logger.info(f"插件已禁用，跳过: {plugin_name}")
                        continue
                    if plugin_name in self.plugins:
                        logger.warning(f"插件已存在，跳过: {plugin_name}")
                        continue

                    await instance.on_load()
                    self.plugins[plugin_name] = instance
                    logger.info(f"插件加载成功: {plugin_name} v{instance.version}")

        except Exception as e:
            logger.error(f"加载插件失败: {file_path}, 错误: {e}")

    async def unload_plugin(self, plugin_name: str) -> None:
        """卸载指定插件"""
        if plugin_name not in self.plugins:
            logger.warning(f"插件未加载: {plugin_name}")
            return
        plugin = self.plugins.pop(plugin_name)
        plugin._cleanup_events()
        await plugin.on_unload()
        logger.info(f"插件已卸载: {plugin_name}")

    async def dispatch_message(self, message: Dict[str, Any]) -> Optional[str]:
        """将消息分发给所有已加载的插件

        Args:
            message: 统一格式的消息字典

        Returns:
            第一个非 None 的插件回复
        """
        for plugin in self.plugins.values():
            try:
                reply = await plugin.on_message(message)
                if reply is not None:
                    return reply
            except Exception as e:
                logger.error(f"插件处理消息失败: {plugin.name}, 错误: {e}")
        return None

    async def unload_all(self) -> None:
        """卸载所有插件"""
        for name in list(self.plugins.keys()):
            await self.unload_plugin(name)


# 全局插件加载器实例
plugin_loader = PluginLoader()
