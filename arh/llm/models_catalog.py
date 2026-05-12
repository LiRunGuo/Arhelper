"""
models.dev model catalog integration

Reference hermes-agent/agent/models_dev.py design:
- Fetch model catalog from https://models.dev/api/v1/models.json
- Disk cache at cache/models_dev.json (1h TTL)
- In-process memory cache
- get_model_info(provider, model_id) query
- search_models(query) fuzzy search
- list_provider_models(provider) list models under a provider

Differences from openrouter_catalog.py:
- openrouter_catalog only queries OpenRouter's catalog (aggregator view)
- models_catalog queries models.dev (more comprehensive, includes direct provider model info)
- Both share the same ModelInfo structure, but data sources are different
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
# Data models
# ===========================================================================

@dataclass
class ModelInfo:
    """models.dev model metadata"""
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
        """Return cost description"""
        if self.input_cost_per_million == 0 and self.output_cost_per_million == 0:
            return "free"
        parts = []
        if self.input_cost_per_million > 0:
            parts.append(f"${self.input_cost_per_million:.2f}/M in")
        if self.output_cost_per_million > 0:
            parts.append(f"${self.output_cost_per_million:.2f}/M out")
        return ", ".join(parts) if parts else "unknown"

    def format_capabilities(self) -> str:
        """Return capability description"""
        caps: List[str] = []
        if self.supports_tools:
            caps.append("tools")
        if self.supports_vision:
            caps.append("vision")
        return ", ".join(caps) if caps else "-"


# ===========================================================================
# Network + cache
# ===========================================================================

MODELS_DEV_URL = "https://models.dev/api.json"
_CACHE_TTL_SECONDS = 3600  # 1 hour
_NETWORK_TIMEOUT = 10.0

# In-process cache
_memory_cache: Optional[Dict[str, List[ModelInfo]]] = None
_memory_cache_ts: float = 0.0
# Flat index: model_key -> ModelInfo (indexed by "provider/model_id")
_flat_index: Optional[Dict[str, ModelInfo]] = None


def _cache_path() -> Path:
    try:
        from arh.core.paths import get_cache_dir
        return get_cache_dir() / "models_dev.json"
    except Exception:
        return Path("data/cache/models_dev.json")


def _load_from_disk() -> Optional[Dict[str, List[ModelInfo]]]:
    """Load from disk cache"""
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
            logger.debug("[ModelsDev] Disk cache expired")
            return None
        result: Dict[str, List[ModelInfo]] = {}
        raw_providers = payload.get("providers", {})
        for prov_id, models_list in raw_providers.items():
            if not isinstance(models_list, list):
                continue
            result[prov_id] = [ModelInfo(**m) for m in models_list]
        return result
    except Exception as e:
        logger.warning(f"[ModelsDev] Failed to read cache: {e}")
        return None


def _save_to_disk(data: Dict[str, List[ModelInfo]]) -> None:
    """Save to disk cache"""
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
        logger.info(f"[ModelsDev] Write cache: {p}")
    except Exception as e:
        logger.warning(f"[ModelsDev] Failed to write cache: {e}")


def _parse_models_dev(raw: Dict[str, Any]) -> Dict[str, List[ModelInfo]]:
    """Parse models.dev API response

    models.dev data structure (2025 format):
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
    # models.dev directly returns {provider_id: {id, name, models: {...}}} format
    # If there's an outer "providers" key, use it; otherwise top level is providers dict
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

            # context_length: models.dev uses limit.context, old format uses context_length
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

            # pricing: models.dev uses cost.input/cost.output, old format uses pricing.input/pricing.output
            cost_raw = model_data.get("cost") or {}
            if isinstance(cost_raw, dict):
                input_cost = _parse_cost(cost_raw.get("input"))
                output_cost = _parse_cost(cost_raw.get("output"))
            else:
                pricing = model_data.get("pricing") or {}
                input_cost = _parse_cost(pricing.get("input"))
                output_cost = _parse_cost(pricing.get("output"))

            # capabilities: models.dev uses tool_call/reasoning/attachment, old format uses capabilities.tools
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
    """Parse pricing (could be "$3.00" or "3.00" or number)"""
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
    """Fetch model catalog from models.dev"""
    try:
        import httpx
    except ImportError:
        logger.warning("[ModelsDev] httpx not installed, cannot fetch catalog")
        return None

    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(MODELS_DEV_URL)
            resp.raise_for_status()
            payload = resp.json()
    except Exception as e:
        logger.warning(f"[ModelsDev] Fetch failed: {e}")
        return None

    if not isinstance(payload, dict):
        return None

    return _parse_models_dev(payload)


def _build_flat_index(data: Dict[str, List[ModelInfo]]) -> Dict[str, ModelInfo]:
    """Build flat index: dual index by "provider/model_id" and "model_id"."""
    index: Dict[str, ModelInfo] = {}
    for prov_id, models in data.items():
        for m in models:
            # provider/model_id index
            index[f"{prov_id}/{m.id}"] = m
            # pure model_id index (later writes overwrite, i.e., same id takes the last occurrence)
            index[m.id] = m
    return index


# ===========================================================================
# Public API
# ===========================================================================

def get_models_dev(
    *,
    force_refresh: bool = False,
    prefer_cache: bool = True,
) -> Dict[str, List[ModelInfo]]:
    """Get models.dev model catalog
    
    Priority (default prefer_cache=True):
      1. In-process memory cache (< 1 hour)
      2. Disk cache (< 1 hour)
      3. Network fetch → update cache
      4. Network failed → fallback to expired disk cache
      5. None → return empty dict (no exception raised)
    """
    global _memory_cache, _memory_cache_ts, _flat_index

    now = time.time()

    if not force_refresh and prefer_cache:
        # 1. Memory cache
        if _memory_cache is not None and now - _memory_cache_ts < _CACHE_TTL_SECONDS:
            return _memory_cache
        # 2. Disk cache
        cached = _load_from_disk()
        if cached is not None:
            _memory_cache = cached
            _memory_cache_ts = now
            _flat_index = _build_flat_index(cached)
            return cached

    # 3. Network
    fresh = _fetch_from_network()
    if fresh is not None:
        _save_to_disk(fresh)
        _memory_cache = fresh
        _memory_cache_ts = now
        _flat_index = _build_flat_index(fresh)
        return fresh

    # 4. Expired disk as fallback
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
                logger.warning("[ModelsDev] Network failed, falling back to expired cache")
                _memory_cache = stale
                _memory_cache_ts = now
                _flat_index = _build_flat_index(stale)
                return stale
        except Exception:
            pass

    # 5. None at all
    return {}


def get_model_info(provider: str, model_id: str) -> Optional[ModelInfo]:
    """Query model info under specified provider

    Args:
        provider: provider id (e.g., "anthropic")
        model_id: model id (e.g., "claude-sonnet-4-20250514")

    Returns:
        ModelInfo or None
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
    """Fuzzy search models (match by id/name)

    Args:
        query: keyword; empty string returns first limit items
        limit: maximum number to return
        provider: only return specified provider
        only_tools: only return models supporting tools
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

    # Sort: tools-capable first, context_length descending
    results.sort(key=lambda m: (not m.supports_tools, -m.context_length))
    return results[:limit]


def list_provider_models(provider: str) -> List[str]:
    """List all model ids under a provider

    Args:
        provider: provider id

    Returns:
        Model id list
    """
    data = get_models_dev()
    models = data.get(provider, [])
    return [m.id for m in models]


def list_providers() -> List[str]:
    """List all provider ids in models.dev"""
    data = get_models_dev()
    return sorted(data.keys())


def find_model(query: str) -> Optional[ModelInfo]:
    """Exact/prefix match for a model
    
    Match priority:
      1. Full "provider/model_id" match
      2. Pure model_id exact match
      3. Substring match (returned when uniquely matched)
    """
    global _flat_index
    # Ensure index is built
    if _flat_index is None:
        get_models_dev()

    if not query or _flat_index is None:
        return None

    q = query.strip()
    ql = q.lower()

    # 1. Full match (with provider prefix)
    if q in _flat_index:
        return _flat_index[q]

    # 2. model_id match without provider
    # (pure model_id in flat index may be overwritten by later provider, need exact search)
    data = get_models_dev()
    for prov_id, models in data.items():
        for m in models:
            if m.id == q:
                return m

    # 3. Substring match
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
