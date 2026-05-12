"""
事件总线module

实现module间's松耦合通信，参考 OpenClaw 's网关事件路由设计。
"""

import asyncio
from collections import defaultdict
from typing import Any, Callable, Coroutine, Dict, List

from arh.core.logger import get_logger

logger = get_logger(__name__)

# async回调class型
AsyncCallback = Callable[..., Coroutine[Any, Any, None]]


class EventBus:
    """事件总线

    supportmodule间's事件订阅with发布，实现松耦合通信。
    使用方式：
        bus = EventBus()
        bus.subscribe("crawler.new_paper", handler)
        await bus.publish("crawler.new_paper", {"title": "...", "url": "..."})
    """

    def __init__(self):
        self._subscribers: Dict[str, List[AsyncCallback]] = defaultdict(list)

    def subscribe(self, event_type: str, callback: AsyncCallback) -> None:
        """订阅事件"""
        self._subscribers[event_type].append(callback)
        logger.debug(f"事件订阅: {event_type} -> {callback.__name__}")

    def unsubscribe(self, event_type: str, callback: AsyncCallback) -> None:
        """cancel订阅"""
        if event_type in self._subscribers:
            self._subscribers[event_type] = [
                cb for cb in self._subscribers[event_type] if cb != callback
            ]

    async def publish(self, event_type: str, data: Any = None) -> None:
        """发布事件"""
        subscribers = self._subscribers.get(event_type, [])
        if not subscribers:
            logger.debug(f"事件无订阅者: {event_type}")
            return

        logger.debug(f"发布事件: {event_type}, 订阅者数: {len(subscribers)}")
        for callback in subscribers:
            try:
                await callback(data)
            except Exception as e:
                logger.error(f"事件processfailed: {event_type}, 回调: {callback.__name__}, error: {e}")

    def clear(self) -> None:
        """清除所有订阅"""
        self._subscribers.clear()


# global事件总线instance
event_bus = EventBus()
