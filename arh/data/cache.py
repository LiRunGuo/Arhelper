"""
缓存管理模块

封装 Redis 缓存操作，提供热点数据缓存能力。
未启用 Redis 时自动降级为内存缓存。
"""

import time
from typing import Any, Dict, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


class MemoryCache:
    """内存缓存（Redis 不可用时的降级方案）"""

    def __init__(self, default_ttl: int = 3600):
        self._cache: Dict[str, tuple] = {}  # key -> (value, expire_time)
        self.default_ttl = default_ttl

    async def get(self, key: str) -> Optional[Any]:
        if key in self._cache:
            value, expire_time = self._cache[key]
            if expire_time > time.time():
                return value
            del self._cache[key]
        return None

    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        ttl = ttl or self.default_ttl
        self._cache[key] = (value, time.time() + ttl)

    async def delete(self, key: str) -> None:
        self._cache.pop(key, None)

    async def exists(self, key: str) -> bool:
        return await self.get(key) is not None

    async def clear(self) -> None:
        self._cache.clear()


class CacheManager:
    """缓存管理器

    优先使用 Redis，不可用时自动降级为内存缓存。
    """

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self._backend: Optional[Any] = None
        self._is_redis = False

    async def init(self) -> None:
        """初始化缓存后端"""
        if self.config.get("enabled", False):
            try:
                import redis.asyncio as redis

                self._backend = redis.from_url(self.config.get("url", "redis://localhost:6379/0"))
                await self._backend.ping()
                self._is_redis = True
                logger.info("Redis 缓存已连接")
            except Exception as e:
                logger.warning(f"Redis 连接失败，降级为内存缓存: {e}")
                self._backend = MemoryCache()
                self._is_redis = False
        else:
            self._backend = MemoryCache()
            logger.info("使用内存缓存")

    async def get(self, key: str) -> Optional[Any]:
        return await self._backend.get(key)

    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        if self._is_redis:
            await self._backend.set(key, value, ex=ttl)
        else:
            await self._backend.set(key, value, ttl)

    async def delete(self, key: str) -> None:
        await self._backend.delete(key)

    async def close(self) -> None:
        if self._is_redis and self._backend:
            await self._backend.close()
