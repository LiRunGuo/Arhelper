"""
学术 API 客户端基类

为所有外部学术 API（Semantic Scholar, OpenAlex, Crossref, Unpaywall 等）
提供统一的速率限制、缓存、重试机制。
"""

import asyncio
import hashlib
import json
import time
from typing import Any, Dict, List, Optional

import httpx

from arh.core.logger import get_logger

logger = get_logger(__name__)


class APIRequestError(Exception):
    """API 请求失败（非 404），调用方可区分「没有数据」和「请求出错」"""
    def __init__(self, source: str, status_code: int = 0, message: str = ""):
        self.source = source
        self.status_code = status_code
        self.message = message
        super().__init__(f"[{source}] HTTP {status_code}: {message}" if status_code else f"[{source}] {message}")


class AsyncRateLimiter:
    """异步速率限制器 — 控制两次请求之间的最小间隔"""

    def __init__(self, min_interval: float = 1.0):
        self._min_interval = min_interval
        self._last_request_time = 0.0
        self._lock = asyncio.Lock()

    async def acquire(self):
        """等待直到可以发送下一个请求"""
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_request_time
            if elapsed < self._min_interval:
                await asyncio.sleep(self._min_interval - elapsed)
            self._last_request_time = time.monotonic()


class AcademicAPIClient:
    """学术 API 客户端基类

    子类需设置:
        source_name: str — API 来源名称（用于日志和缓存 key）
        base_url: str — API 基础 URL

    提供:
        - 异步 HTTP GET/POST（httpx）
        - 速率限制（AsyncRateLimiter）
        - 内存缓存（TTL）
        - 自动重试（指数退避）
        - 超时控制
    """

    source_name: str = ""
    base_url: str = ""

    def __init__(
        self,
        rate_limit: float = 1.0,
        cache_ttl: int = 3600,
        timeout: float = 30.0,
        max_retries: int = 3,
    ):
        self._rate_limiter = AsyncRateLimiter(rate_limit)
        self._cache_ttl = cache_ttl
        self._timeout = timeout
        self._max_retries = max_retries
        self._cache: Dict[str, tuple] = {}  # {key: (value, expire_time)}

    async def get(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        use_cache: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """GET 请求 — 带速率限制、缓存、重试"""
        cache_key = self._make_cache_key("GET", url, params)

        # 1. 检查缓存
        if use_cache:
            cached = self._get_from_cache(cache_key)
            if cached is not None:
                logger.debug(f"[{self.source_name}] cache hit: {cache_key[:80]}")
                return cached

        # 2. 速率限制
        await self._rate_limiter.acquire()

        # 3. HTTP 请求 + 重试
        response_data = await self._request_with_retry("GET", url, params, headers)

        # 4. 写入缓存
        if response_data is not None and use_cache:
            self._set_cache(cache_key, response_data)

        return response_data

    async def post(
        self,
        url: str,
        json_body: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """POST 请求 — 带速率限制和重试（不缓存 POST 结果）"""
        await self._rate_limiter.acquire()
        return await self._request_with_retry("POST", url, json_body=json_body, headers=headers)

    async def _request_with_retry(
        self,
        method: str,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        json_body: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """带指数退避重试的 HTTP 请求"""
        default_headers = {
            "User-Agent": f"ARH-AcademicBot/0.1 ({self.source_name})",
            "Accept": "application/json",
        }
        if headers:
            default_headers.update(headers)

        last_error = None
        for attempt in range(1, self._max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self._timeout, follow_redirects=True) as client:
                    if method == "GET":
                        resp = await client.get(url, params=params, headers=default_headers)
                    else:
                        resp = await client.post(url, json=json_body, headers=default_headers)

                    if resp.status_code == 429:
                        # 速率限制被触发
                        retry_after = float(resp.headers.get("Retry-After", "5"))
                        logger.warning(
                            f"[{self.source_name}] rate limited, retrying in {retry_after}s "
                            f"(attempt {attempt}/{self._max_retries})"
                        )
                        await asyncio.sleep(retry_after)
                        continue

                    if resp.status_code >= 500:
                        # 服务端错误，重试
                        logger.warning(
                            f"[{self.source_name}] server error {resp.status_code}, "
                            f"retrying (attempt {attempt}/{self._max_retries})"
                        )
                        await asyncio.sleep(2 ** attempt)
                        continue

                    if resp.status_code == 404:
                        return None

                    # 403 通常是 API key 无效，记录明确错误
                    if resp.status_code == 403:
                        logger.error(
                            f"[{self.source_name}] HTTP 403 Forbidden — API key 可能无效或缺失。"
                            f"请检查 config.yaml 中的 {self.source_name}_api_key 配置。"
                        )
                        return None

                    resp.raise_for_status()
                    return resp.json()

            except httpx.TimeoutException:
                last_error = f"timeout after {self._timeout}s"
                logger.warning(
                    f"[{self.source_name}] {last_error} (attempt {attempt}/{self._max_retries})"
                )
                await asyncio.sleep(2 ** attempt)
            except httpx.HTTPStatusError as e:
                last_error = f"HTTP {e.response.status_code}"
                logger.warning(
                    f"[{self.source_name}] {last_error} (attempt {attempt}/{self._max_retries})"
                )
                if e.response.status_code < 500:
                    return None  # 客户端错误不重试
                await asyncio.sleep(2 ** attempt)
            except Exception as e:
                last_error = str(e)
                logger.warning(
                    f"[{self.source_name}] request failed: {last_error} "
                    f"(attempt {attempt}/{self._max_retries})"
                )
                await asyncio.sleep(2 ** attempt)

        logger.error(f"[{self.source_name}] all {self._max_retries} retries failed: {last_error}")
        return None

    # ---- 缓存 ----

    def _make_cache_key(self, method: str, url: str, params: Optional[Dict] = None) -> str:
        """生成缓存 key"""
        raw = f"{self.source_name}:{method}:{url}:{json.dumps(params or {}, sort_keys=True)}"
        return hashlib.md5(raw.encode()).hexdigest()

    def _get_from_cache(self, key: str) -> Optional[Dict]:
        """从内存缓存读取"""
        entry = self._cache.get(key)
        if entry is None:
            return None
        value, expire_time = entry
        if time.time() > expire_time:
            del self._cache[key]
            return None
        return value

    def _set_cache(self, key: str, value: Dict) -> None:
        """写入内存缓存"""
        self._cache[key] = (value, time.time() + self._cache_ttl)

    def clear_cache(self) -> None:
        """清空缓存"""
        self._cache.clear()
