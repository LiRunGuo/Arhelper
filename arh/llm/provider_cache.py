"""
ProviderCache — LLM Provider instancecache

旧 dispatch_stream 每轮都 `provider_cls(config.llm.model_dump())` 重建：
  - 每次新建 httpx.AsyncClient（connect池失效）
  - Anthropic ephemeral prompt cache 跨轮无法命中
  - Provider 健康探测 + 智能降级逻辑（fallback / unreachable process）每轮重跑

本module提供 `resolve_provider()`：
  - input：when前 LLM config（provider_name/model/base_url/api_key）
  - output：(provider_instance, active_provider_name)
  - cache：相同configreturn同一个instance；config变更（key 变化）失效旧instance

设计：
  - cachekey = (provider_name, model, base_url, api_key) 'stuple
  - process内global单cache（dispatch_stream in多 session 下shared同一个 provider instance
    is安全's，因为 provider 自身无 session status，仅is httpx Client + config）
  - thread安全：dict write加锁，read无锁（dict 自身in CPython 下原子访问）
  - 显式 invalidate API：/llm set / /model command切换后清cache

healthy / auth_failed / unreachable 等智能降级逻辑保留in dispatch_stream 内，
本module仅做"已知config → 已构建instance"'smap。
"""

from __future__ import annotations

import threading
from typing import Any, Dict, Optional, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


_CacheKey = Tuple[str, str, str, str]
_cache: Dict[_CacheKey, Any] = {}
_lock = threading.Lock()


def _make_key(provider_name: str, llm_config: Dict[str, Any]) -> _CacheKey:
    return (
        provider_name or "",
        llm_config.get("model", "") or "",
        llm_config.get("base_url", "") or "",
        # api_key 也参with key — 切 key required重建（旧 client 持有's认证态作废）
        llm_config.get("api_key", "") or "",
    )


def get_or_build(
    provider_name: str,
    llm_config: Dict[str, Any],
    provider_cls: type,
) -> Any:
    """getcache's provider instance，未命中时构建并cache。

    Args:
        provider_name: provider id（"openai" / "anthropic" / "ollama" / ...）
        llm_config: 完整 llm config dict（model_dump 结果）
        provider_cls: BaseLLMProvider 子class

    Returns:
        provider instance
    """
    key = _make_key(provider_name, llm_config)

    # fast path：cache hit（无锁；dict 读in CPython 下原子）
    cached = _cache.get(key)
    if cached is not None:
        return cached

    # slow path：构建 + cache（加锁防 race condition）
    with _lock:
        cached = _cache.get(key)
        if cached is not None:
            return cached
        instance = provider_cls(llm_config)
        _cache[key] = instance
        logger.debug(
            f"[ProviderCache] built new {provider_name} instance "
            f"(model={llm_config.get('model', '?')}, key={key[:2]}...)"
        )
        return instance


def invalidate(provider_name: Optional[str] = None) -> int:
    """清cache。

    Args:
        provider_name: 仅清此 provider 's所有instance；None table示全清

    Returns:
        清掉'sinstancecount
    """
    with _lock:
        if provider_name is None:
            count = len(_cache)
            _cache.clear()
            logger.info(f"[ProviderCache] cleared all {count} cached providers")
            return count
        keys_to_drop = [k for k in _cache if k[0] == provider_name]
        for k in keys_to_drop:
            _cache.pop(k, None)
        logger.info(
            f"[ProviderCache] cleared {len(keys_to_drop)} {provider_name} providers"
        )
        return len(keys_to_drop)


def cache_size() -> int:
    """when前cache's provider instance数（debug / 测试用）"""
    return len(_cache)
