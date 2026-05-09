"""
models.dev 模型目录集成

参考 hermes-agent/agent/models_dev.py 的设计：
- 从 https://models.dev/api/v1/models.json 拉取模型目录
- 磁盘缓存到 cache/models_dev.json（1h TTL）
- 进程内内存缓存
- get_model_info(provider, model_id) 查询
- search_models(query) 模糊搜索
- list_provider_models(provider) 列出某 provider 下的模型

与 openrouter_catalog.py 的区别：
- openrouter_catalog 只查 OpenRouter 的目录（聚合器视角）
- models_catalog 查 models.dev（更全面，包含直连 provider 的模型信息）
- 两者共享同一个 ModelInfo 结构，但数据源不同
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


# ===========================================================================
# 数据模型
# ===========================================================================

@dataclass
class ModelInfo:
    """models.dev 模型元信息"""
    id: str                                 # e.g. "claude-sonnet-4-20250514"
    name: str = ""                          # human-readable
    provider: str = ""                      # provider slug e.g. "anthropic"
    context_length: int = 128000            # tokens
    input_cost_per_million: float = 0.0     # $/M input tokens
    output_cost_per_million: float = 0.0   # $/M output tokens
    supports_tools: bool = False
    supports_vision: bool = False
    modality: str = "text"                  # text | text+image | etc.

    def format_cost(self) -> str:
        """返回成本描述"""
        if self.input_cost_per_million == 0 and self.output_cost_per_million == 0:
            return "free"
        parts = []
        if self.input_cost_per_million > 0:
            parts.append(f"${self.input_cost_per_million:.2f}/M in")
        if self.output_cost_per_million > 0:
            parts.append(f"${self.output_cost_per_million:.2f}/M out")
        return ", ".join(parts) if parts else "unknown"

    def format_capabilities(self) -> str:
        """返回能力描述"""
        caps: List[str] = []
        if self.supports_tools:
            caps.append("tools")
        if self.supports_vision:
            caps.append("vision")
        return ", ".join(caps) if caps else "-"


# ===========================================================================
# 网络 + 缓存
# ===========================================================================

MODELS_DEV_URL = "https://models.dev/api.json"
_CACHE_TTL_SECONDS = 3600  # 1 小时
_NETWORK_TIMEOUT = 10.0

# 进程内缓存
_memory_cache: Optional[Dict[str, List[ModelInfo]]] = None
_memory_cache_ts: float = 0.0
# 扁平索引：model_key -> ModelInfo（按 "provider/model_id" 索引）
_flat_index: Optional[Dict[str, ModelInfo]] = None


def _cache_path() -> Path:
    try:
        from arh.core.paths import get_cache_dir
        return get_cache_dir() / "models_dev.json"
    except Exception:
        return Path("data/cache/models_dev.json")


def _load_from_disk() -> Optional[Dict[str, List[ModelInfo]]]:
    """从磁盘缓存加载"""
    p = _cache_path()
    if not p.exists():
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if not isinstance(payload, dict):
            return None
        cached_at = float(payload.get("cached_at", 0))
        if time.time() - cached_at > _CACHE_TTL_SECONDS:
            logger.debug("[ModelsDev] 磁盘缓存已过期")
            return None
        result: Dict[str, List[ModelInfo]] = {}
        raw_providers = payload.get("providers", {})
        for prov_id, models_list in raw_providers.items():
            if not isinstance(models_list, list):
                continue
            result[prov_id] = [ModelInfo(**m) for m in models_list]
        return result
    except Exception as e:
        logger.warning(f"[ModelsDev] 读缓存失败: {e}")
        return None


def _save_to_disk(data: Dict[str, List[ModelInfo]]) -> None:
    """保存到磁盘缓存"""
    p = _cache_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        serializable = {}
        for prov_id, models in data.items():
            serializable[prov_id] = [asdict(m) for m in models]
        with open(p, "w", encoding="utf-8") as f:
            json.dump({
                "cached_at": time.time(),
                "count": sum(len(v) for v in data.values()),
                "providers": serializable,
            }, f, ensure_ascii=False, indent=2)
        logger.info(f"[ModelsDev] 写缓存: {p}")
    except Exception as e:
        logger.warning(f"[ModelsDev] 写缓存失败: {e}")


def _parse_models_dev(raw: Dict[str, Any]) -> Dict[str, List[ModelInfo]]:
    """解析 models.dev API 响应

    models.dev 的数据结构（2025 格式）：
    {
      "anthropic": {
        "id": "anthropic",
        "name": "Anthropic",
        "env": ["ANTHROPIC_API_KEY"],
        "api": "https://api.anthropic.com",
        "models": {
          "claude-sonnet-4-20250514": {
            "name": "Claude Sonnet 4",
            "limit": {"context": 200000, "output": 16384},
            "cost": {"input": 3.00, "output": 15.00},
            "tool_call": true,
            "modalities": {"input": ["text", "image"], "output": ["text"]},
            ...
          }
        }
      }
    }
    """
    result: Dict[str, List[ModelInfo]] = {}
    # models.dev 直接返回 {provider_id: {id, name, models: {...}}} 格式
    # 如果有外层 "providers" key 则取之，否则顶层就是 providers dict
    if "providers" in raw and isinstance(raw["providers"], dict):
        providers = raw["providers"]
    else:
        providers = raw
    if not isinstance(providers, dict):
        return result

    for prov_id, prov_data in providers.items():
        if not isinstance(prov_data, dict):
            continue
        models_raw = prov_data.get("models", {})
        if not isinstance(models_raw, dict):
            continue

        models: List[ModelInfo] = []
        for model_id, model_data in models_raw.items():
            if not isinstance(model_data, dict):
                continue

            # context_length: models.dev 用 limit.context，旧格式用 context_length
            ctx = 128000
            limit_raw = model_data.get("limit") or {}
            if isinstance(limit_raw, dict) and limit_raw.get("context"):
                try:
                    ctx = int(limit_raw["context"])
                except (TypeError, ValueError):
                    pass
            elif model_data.get("context_length"):
                try:
                    ctx = int(model_data["context_length"])
                except (TypeError, ValueError):
                    pass

            # pricing: models.dev 用 cost.input/cost.output，旧格式用 pricing.input/pricing.output
            cost_raw = model_data.get("cost") or {}
            if isinstance(cost_raw, dict):
                input_cost = _parse_cost(cost_raw.get("input"))
                output_cost = _parse_cost(cost_raw.get("output"))
            else:
                pricing = model_data.get("pricing") or {}
                input_cost = _parse_cost(pricing.get("input"))
                output_cost = _parse_cost(pricing.get("output"))

            # capabilities: models.dev 用 tool_call/reasoning/attachment，旧格式用 capabilities.tools
            supports_tools = bool(model_data.get("tool_call", False))
            if not supports_tools:
                caps = model_data.get("capabilities") or {}
                supports_tools = bool(caps.get("tools", False))

            supports_vision = False
            modalities_in = model_data.get("modalities", {}).get("input", [])
            if isinstance(modalities_in, list) and "image" in modalities_in:
                supports_vision = True

            # modality
            modality = "text"
            if supports_vision:
                modality = "text+image"

            models.append(ModelInfo(
                id=model_id,
                name=model_data.get("name") or model_id,
                provider=prov_id,
                context_length=ctx,
                input_cost_per_million=input_cost,
                output_cost_per_million=output_cost,
                supports_tools=supports_tools,
                supports_vision=supports_vision,
                modality=modality,
            ))

        if models:
            result[prov_id] = models

    return result


def _parse_cost(value: Any) -> float:
    """解析定价（可能是 "$3.00" 或 "3.00" 或数字）"""
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = value.replace("$", "").replace(",", "").strip()
        try:
            return float(cleaned)
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def _fetch_from_network(timeout: float = _NETWORK_TIMEOUT) -> Optional[Dict[str, List[ModelInfo]]]:
    """从 models.dev 拉取模型目录"""
    try:
        import httpx
    except ImportError:
        logger.warning("[ModelsDev] httpx 未安装，无法拉取目录")
        return None

    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(MODELS_DEV_URL)
            resp.raise_for_status()
            payload = resp.json()
    except Exception as e:
        logger.warning(f"[ModelsDev] 拉取失败: {e}")
        return None

    if not isinstance(payload, dict):
        return None

    return _parse_models_dev(payload)


def _build_flat_index(data: Dict[str, List[ModelInfo]]) -> Dict[str, ModelInfo]:
    """构建扁平索引：按 "provider/model_id" 和 "model_id" 双重索引"""
    index: Dict[str, ModelInfo] = {}
    for prov_id, models in data.items():
        for m in models:
            # provider/model_id 索引
            index[f"{prov_id}/{m.id}"] = m
            # 纯 model_id 索引（后写入覆盖，即同 id 的取最后出现的）
            index[m.id] = m
    return index


# ===========================================================================
# 公开 API
# ===========================================================================

def get_models_dev(
    *,
    force_refresh: bool = False,
    prefer_cache: bool = True,
) -> Dict[str, List[ModelInfo]]:
    """获取 models.dev 模型目录

    优先级（默认 prefer_cache=True）：
      1. 进程内内存缓存（< 1 小时）
      2. 磁盘缓存（< 1 小时）
      3. 网络拉取 → 更新缓存
      4. 网络失败 → 降级读过期磁盘缓存
      5. 都没有 → 返回空 dict（不抛异常）
    """
    global _memory_cache, _memory_cache_ts, _flat_index

    now = time.time()

    if not force_refresh and prefer_cache:
        # 1. 内存缓存
        if _memory_cache is not None and now - _memory_cache_ts < _CACHE_TTL_SECONDS:
            return _memory_cache
        # 2. 磁盘缓存
        cached = _load_from_disk()
        if cached is not None:
            _memory_cache = cached
            _memory_cache_ts = now
            _flat_index = _build_flat_index(cached)
            return cached

    # 3. 网络
    fresh = _fetch_from_network()
    if fresh is not None:
        _save_to_disk(fresh)
        _memory_cache = fresh
        _memory_cache_ts = now
        _flat_index = _build_flat_index(fresh)
        return fresh

    # 4. 过期磁盘作为兜底
    p = _cache_path()
    if p.exists():
        try:
            with open(p, "r", encoding="utf-8") as f:
                payload = json.load(f)
            raw_providers = payload.get("providers", {})
            stale: Dict[str, List[ModelInfo]] = {}
            for prov_id, models_list in raw_providers.items():
                if isinstance(models_list, list):
                    stale[prov_id] = [ModelInfo(**m) for m in models_list]
            if stale:
                logger.warning("[ModelsDev] 网络失败，降级使用过期缓存")
                _memory_cache = stale
                _memory_cache_ts = now
                _flat_index = _build_flat_index(stale)
                return stale
        except Exception:
            pass

    # 5. 完全没有
    return {}


def get_model_info(provider: str, model_id: str) -> Optional[ModelInfo]:
    """查询指定 provider 下的模型信息

    Args:
        provider: provider id（如 "anthropic"）
        model_id: 模型 id（如 "claude-sonnet-4-20250514"）

    Returns:
        ModelInfo 或 None
    """
    data = get_models_dev()
    models = data.get(provider, [])
    for m in models:
        if m.id == model_id:
            return m
    return None


def search_models(
    query: str,
    *,
    limit: int = 20,
    provider: str = "",
    only_tools: bool = False,
) -> List[ModelInfo]:
    """模糊搜索模型（按 id/name 匹配）

    Args:
        query: 关键词；空字符串返回前 limit 个
        limit: 最多返回多少个
        provider: 只返回指定 provider
        only_tools: 只返回支持 tools 的模型
    """
    data = get_models_dev()
    results: List[ModelInfo] = []
    ql = (query or "").strip().lower()

    for prov_id, models in data.items():
        if provider and prov_id != provider:
            continue
        for m in models:
            if only_tools and not m.supports_tools:
                continue
            if ql:
                if (ql not in m.id.lower()
                        and ql not in m.name.lower()):
                    continue
            results.append(m)

    # 排序：tools-capable 优先，context_length 降序
    results.sort(key=lambda m: (not m.supports_tools, -m.context_length))
    return results[:limit]


def list_provider_models(provider: str) -> List[str]:
    """列出某 provider 下的所有模型 id

    Args:
        provider: provider id

    Returns:
        模型 id 列表
    """
    data = get_models_dev()
    models = data.get(provider, [])
    return [m.id for m in models]


def list_providers() -> List[str]:
    """列出 models.dev 中的所有 provider id"""
    data = get_models_dev()
    return sorted(data.keys())


def find_model(query: str) -> Optional[ModelInfo]:
    """精确/前缀匹配一个模型

    匹配优先级：
      1. 完整 "provider/model_id" 匹配
      2. 纯 model_id 精确匹配
      3. 子串匹配（唯一命中时返回）
    """
    global _flat_index
    # 确保索引已建
    if _flat_index is None:
        get_models_dev()

    if not query or _flat_index is None:
        return None

    q = query.strip()
    ql = q.lower()

    # 1. 完整匹配（含 provider 前缀）
    if q in _flat_index:
        return _flat_index[q]

    # 2. 不含 provider 的 model_id 匹配
    # (扁平索引中纯 model_id 可能被后面的 provider 覆盖，需要精确查找)
    data = get_models_dev()
    for prov_id, models in data.items():
        for m in models:
            if m.id == q:
                return m

    # 3. 子串匹配
    hits = [m for key, m in _flat_index.items() if ql in key.lower()]
    if len(hits) == 1:
        return hits[0]

    return None


__all__ = [
    "ModelInfo",
    "get_models_dev",
    "get_model_info",
    "search_models",
    "list_provider_models",
    "list_providers",
    "find_model",
    "MODELS_DEV_URL",
]
