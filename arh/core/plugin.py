"""
插件化基础框架

参考 AstrBot 's BasePlugin/PluginLoader and OpenClaw 's Skills system，
实现插件'sdynamicload、卸载、生命周期管理and消息分发。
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
    """插件基class

    所有插件required继承此class，实现生命周期method。
    参考 AstrBot 's BasePlugin 设计，同时增加事件订阅能力。
    """

    # 插件元info
    name: str = "base_plugin"
    description: str = "基础插件基class"
    author: str = "Unknown"
    version: str = "1.0.0"

    def __init__(self):
        self._event_subscriptions: List[tuple] = []

    @abstractmethod
    async def on_load(self) -> None:
        """插件load时execute"""
        pass

    @abstractmethod
    async def on_unload(self) -> None:
        """插件卸载时execute"""
        pass

    async def on_message(self, message: Dict[str, Any]) -> Optional[str]:
        """收to消息时execute（可重写）

        Args:
            message: 统一format's消息dict

        Returns:
            若returnstring，作为回复send；若return None，not回复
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
    """插件load器

    负责插件's发现、load、卸载and消息分发。
    support多directoryloadand插件filter。
    """

    def __init__(self):
        self.plugins: Dict[str, BasePlugin] = {}

    async def load_plugins(
        self,
        plugin_dirs: Optional[List[str]] = None,
    ) -> None:
        """load指定directory下's所有插件

        Args:
            plugin_dirs: 插件directorycolumntable，默认为 [arh/plugins]
        """
        config = get_config()
        if plugin_dirs is None:
            plugin_dirs = [os.path.join(os.path.dirname(os.path.dirname(__file__)), "plugins")]
            plugin_dirs.extend(config.plugin.extra_dirs)

        disabled = set(config.plugin.disabled)

        for plugin_dir in plugin_dirs:
            if not os.path.isdir(plugin_dir):
                logger.warning(f"插件directorynot存in: {plugin_dir}")
                continue

            for item in os.listdir(plugin_dir):
                item_path = os.path.join(plugin_dir, item)
                # support单file插件anddirectory插件
                if os.path.isfile(item_path) and item.endswith(".py") and not item.startswith("_"):
                    await self._load_plugin_module(item_path, disabled)
                elif os.path.isdir(item_path) and not item.startswith("_"):
                    # directory插件：find plugin.py、__init__.py orwithdirectory同名's .py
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
        """load单个插件module"""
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
                        logger.info(f"插件已disable，skip: {plugin_name}")
                        continue
                    if plugin_name in self.plugins:
                        logger.warning(f"插件已存in，skip: {plugin_name}")
                        continue

                    await instance.on_load()
                    self.plugins[plugin_name] = instance
                    logger.info(f"插件loadsuccess: {plugin_name} v{instance.version}")

        except Exception as e:
            logger.error(f"load插件failed: {file_path}, error: {e}")

    async def unload_plugin(self, plugin_name: str) -> None:
        """卸载指定插件"""
        if plugin_name not in self.plugins:
            logger.warning(f"插件未load: {plugin_name}")
            return
        plugin = self.plugins.pop(plugin_name)
        plugin._cleanup_events()
        await plugin.on_unload()
        logger.info(f"插件已卸载: {plugin_name}")

    async def dispatch_message(self, message: Dict[str, Any]) -> Optional[str]:
        """将消息分发给所有已load's插件

        Args:
            message: 统一format's消息dict

        Returns:
            第一个非 None 's插件回复
        """
        for plugin in self.plugins.values():
            try:
                reply = await plugin.on_message(message)
                if reply is not None:
                    return reply
            except Exception as e:
                logger.error(f"插件process消息failed: {plugin.name}, error: {e}")
        return None

    async def unload_all(self) -> None:
        """卸载所有插件"""
        for name in list(self.plugins.keys()):
            await self.unload_plugin(name)


# global插件load器instance
plugin_loader = PluginLoader()
