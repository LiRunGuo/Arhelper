"""
ProviderCache — LLM Provider 实例缓存

旧 dispatch_stream 每轮都 `provider_cls(config.llm.model_dump())` 重建：
  - 每次新建 httpx.AsyncClient（连接池失效）
  - Anthropic ephemeral prompt cache 跨轮无法命中
  - Provider 健康探测 + 智能降级逻辑（fallback / unreachable 处理）每轮重跑

本模块提供 `resolve_provider()`：
  - 输入：当前 LLM 配置（provider_name/model/base_url/api_key）
  - 输出：(provider_instance, active_provider_name)
  - 缓存：相同配置返回同一个实例；配置变更（key 变化）失效旧实例

设计：
  - 缓存键 = (provider_name, model, base_url, api_key) 的元组
  - 进程内全局单缓存（dispatch_stream 在多 session 下共享同一个 provider 实例
    是安全的，因为 provider 自身无 session 状态，仅是 httpx Client + 配置）
  - 线程安全：dict 写入加锁，读取无锁（dict 自身在 CPython 下原子访问）
  - 显式 invalidate API：/llm set / /model 命令切换后清缓存

healthy / auth_failed / unreachable 等智能降级逻辑保留在 dispatch_stream 内，
本模块仅做"已知配置 → 已构建实例"的映射。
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
        # api_key 也参与 key — 切了 key 必须重建（旧 client 持有的认证态作废）
        llm_config.get("api_key", "") or "",
    )


def get_or_build(
    provider_name: str,
    llm_config: Dict[str, Any],
    provider_cls: type,
) -> Any:
    """获取缓存的 provider 实例，未命中时构建并缓存。

    Args:
        provider_name: provider id（"openai" / "anthropic" / "ollama" / ...）
        llm_config: 完整 llm 配置 dict（model_dump 结果）
        provider_cls: BaseLLMProvider 子类

    Returns:
        provider 实例
    """
    key = _make_key(provider_name, llm_config)

    # fast path：cache hit（无锁；dict 读在 CPython 下原子）
    cached = _cache.get(key)
    if cached is not None:
        return cached

    # slow path：构建 + 缓存（加锁防 race condition）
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
    """清缓存。

    Args:
        provider_name: 仅清此 provider 的所有实例；None 表示全清

    Returns:
        清掉的实例数量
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
    """当前缓存的 provider 实例数（调试 / 测试用）"""
    return len(_cache)
