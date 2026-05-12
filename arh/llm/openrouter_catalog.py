"""
OpenRouter 模型directory fetcher + cache

参考 hermes-agent/hermes_cli/models.py 's fetch_openrouter_models：
- GET https://openrouter.ai/api/v1/models （公开 API，无需鉴权）
- parse每个模型's id / pricing / context_length / tool support / vision support
- diskcacheto $ARH_HOME/cache/openrouter_models.json（1h TTL）
- process内memorycache（避免单次会话duplicate读盘）
- 网络failed时降级读cache；仍failed时returnNonecolumntable但not抛exception

用法：
    from arh.llm.openrouter_catalog import get_openrouter_models, find_model
    models = get_openrouter_models()          # List[ModelInfo]
    info = find_model("kimi")                 # ModelInfo or None
    matches = search_models("sonnet", limit=10)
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


# ---- 数据模型 ----

@dataclass
class ModelInfo:
    """OpenRouter 模型元info（已cropto ARH 用to'sfield）"""
    id: str                                 # e.g. "moonshotai/kimi-k2.6"
    name: str = ""                          # human-readable
    context_length: int = 0                 # tokens
    max_output: int = 0                     # tokens
    cost_input: float = 0.0                 # $/M tokens
    cost_output: float = 0.0                # $/M tokens
    cost_cache_read: Optional[float] = None # $/M tokens（optional）
    supports_tools: bool = False            # isnotsupport function calling
    supports_vision: bool = False
    supports_reasoning: bool = False        # is_reasoning / thinking mode
    is_free: bool = False                   # :free tier
    modalities_in: List[str] = field(default_factory=list)
    modalities_out: List[str] = field(default_factory=list)
    description: str = ""

    @property
    def provider(self) -> str:
        """from id 提取 provider slug（"moonshotai/kimi-k2.6" → "moonshotai"）"""
        return self.id.split("/", 1)[0] if "/" in self.id else ""

    @property
    def short_name(self) -> str:
        return self.id.split("/", 1)[-1] if "/" in self.id else self.id

    def has_cost_data(self) -> bool:
        return self.cost_input > 0 or self.cost_output > 0

    def format_cost(self) -> str:
        """return '$0.14/M in, $0.42/M out[, cache read $0.05/M]'"""
        if not self.has_cost_data():
            return "free" if self.is_free else "unknown"
        parts = [f"${self.cost_input:.2f}/M in", f"${self.cost_output:.2f}/M out"]
        if self.cost_cache_read is not None:
            parts.append(f"cache read ${self.cost_cache_read:.2f}/M")
        return ", ".join(parts)

    def format_capabilities(self) -> str:
        caps: List[str] = []
        if self.supports_reasoning:
            caps.append("reasoning")
        if self.supports_tools:
            caps.append("tools")
        if self.supports_vision:
            caps.append("vision")
        if self.modalities_out and any(
            m in ("audio",) for m in self.modalities_out
        ):
            caps.append("audio-out")
        return ", ".join(caps) if caps else "-"


# ---- 网络 + cache ----

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
_CACHE_TTL_SECONDS = 3600  # 1 小时
_NETWORK_TIMEOUT = 8.0

# process内cache
_memory_cache: Optional[List[ModelInfo]] = None
_memory_cache_ts: float = 0.0


def _cache_path() -> Path:
    try:
        from arh.core.paths import get_cache_dir
        return get_cache_dir() / "openrouter_models.json"
    except Exception:
        return Path("data/cache/openrouter_models.json")


def _load_from_disk() -> Optional[List[ModelInfo]]:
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
            logger.debug(
                f"[OpenRouterCatalog] diskcache已ed期（{int(time.time() - cached_at)}s）"
            )
            return None
        models = [ModelInfo(**m) for m in payload.get("models", [])]
        return models
    except Exception as e:
        logger.warning(f"[OpenRouterCatalog] 读cachefailed: {e}")
        return None


def _save_to_disk(models: List[ModelInfo]) -> None:
    p = _cache_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump({
                "cached_at": time.time(),
                "count": len(models),
                "models": [asdict(m) for m in models],
            }, f, ensure_ascii=False, indent=2)
        logger.info(
            f"[OpenRouterCatalog] 写cache: {len(models)} 个模型 → {p}"
        )
    except Exception as e:
        logger.warning(f"[OpenRouterCatalog] 写cachefailed: {e}")


def _parse_model(raw: Dict[str, Any]) -> Optional[ModelInfo]:
    """把 OpenRouter /api/v1/models 's一条 raw 记录parse成 ModelInfo"""
    mid = raw.get("id") or ""
    if not mid:
        return None

    # pricing isstring形式's每 token 价格；换算成 $/M
    pricing = raw.get("pricing") or {}

    def _to_mcost(key: str) -> float:
        v = pricing.get(key)
        if v is None:
            return 0.0
        try:
            return float(v) * 1_000_000.0
        except (TypeError, ValueError):
            return 0.0

    # context length
    ctx = raw.get("context_length") or 0
    try:
        ctx = int(ctx)
    except (TypeError, ValueError):
        ctx = 0

    top_provider = raw.get("top_provider") or {}
    max_out = top_provider.get("max_completion_tokens") or 0
    try:
        max_out = int(max_out)
    except (TypeError, ValueError):
        max_out = 0

    # capabilities
    architecture = raw.get("architecture") or {}
    modalities_in = architecture.get("input_modalities") or architecture.get("modality", "").split("+")
    if isinstance(modalities_in, str):
        modalities_in = [modalities_in]
    modalities_in = [m.strip() for m in modalities_in if m and isinstance(m, str)]
    modalities_out = architecture.get("output_modalities") or ["text"]
    if isinstance(modalities_out, str):
        modalities_out = [modalities_out]

    supports_vision = "image" in modalities_in or "vision" in str(raw).lower()

    supported_params = raw.get("supported_parameters") or []
    supports_tools = (
        "tools" in supported_params
        or "tool_choice" in supported_params
        or raw.get("supports_tool_calls") is True
    )
    supports_reasoning = (
        "reasoning" in supported_params
        or "include_reasoning" in supported_params
        or "thinking" in str(raw.get("description", "")).lower()
    )

    is_free = (
        mid.endswith(":free")
        or (pricing.get("prompt") == "0" and pricing.get("completion") == "0")
    )

    cache_read = pricing.get("input_cache_read")
    cost_cache_read = None
    if cache_read is not None:
        try:
            cost_cache_read = float(cache_read) * 1_000_000.0
        except (TypeError, ValueError):
            pass

    return ModelInfo(
        id=mid,
        name=raw.get("name") or mid,
        context_length=ctx,
        max_output=max_out,
        cost_input=_to_mcost("prompt"),
        cost_output=_to_mcost("completion"),
        cost_cache_read=cost_cache_read,
        supports_tools=bool(supports_tools),
        supports_vision=bool(supports_vision),
        supports_reasoning=bool(supports_reasoning),
        is_free=bool(is_free),
        modalities_in=modalities_in,
        modalities_out=modalities_out,
        description=(raw.get("description") or "")[:240],
    )


def _fetch_from_network(timeout: float = _NETWORK_TIMEOUT) -> Optional[List[ModelInfo]]:
    """from OpenRouter 拉取模型directory；网络failedreturn None"""
    try:
        import httpx
    except ImportError:
        logger.warning("[OpenRouterCatalog] httpx 未安装，无法拉取directory")
        return None

    headers = {
        "User-Agent": "arh-agent/0.2",
        "Accept": "application/json",
    }
    # 如有 key 就带上（提高限流）
    key = os.environ.get("OPENROUTER_API_KEY") or os.environ.get("ARH_LLM_API_KEY")
    if key:
        headers["Authorization"] = f"Bearer {key}"

    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(OPENROUTER_MODELS_URL, headers=headers)
            resp.raise_for_status()
            payload = resp.json()
    except Exception as e:
        logger.warning(f"[OpenRouterCatalog] 拉取 OpenRouter failed: {e}")
        return None

    raw_list = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(raw_list, list):
        logger.warning("[OpenRouterCatalog] responseformatnot对")
        return None

    models: List[ModelInfo] = []
    for raw in raw_list:
        if not isinstance(raw, dict):
            continue
        m = _parse_model(raw)
        if m:
            models.append(m)
    logger.info(f"[OpenRouterCatalog] 拉取 {len(models)} 个模型")
    return models


# ---- 公开 API ----

def get_openrouter_models(
    *,
    force_refresh: bool = False,
    prefer_cache: bool = True,
) -> List[ModelInfo]:
    """get OpenRouter 模型columntable

    优先级（默认 prefer_cache=True）：
      1. process内memorycache（< 1 小时）
      2. diskcache（< 1 小时）
      3. 网络拉取 → updatecache
      4. 网络failed → 降级读ed期diskcache
      5. 都没有 → returnNonecolumntable（not抛exception）

    force_refresh=True 时skip前两层直接拉网络。
    """
    global _memory_cache, _memory_cache_ts

    now = time.time()

    if not force_refresh and prefer_cache:
        # 1. memorycache
        if _memory_cache is not None and now - _memory_cache_ts < _CACHE_TTL_SECONDS:
            return _memory_cache
        # 2. diskcache
        cached = _load_from_disk()
        if cached is not None:
            _memory_cache = cached
            _memory_cache_ts = now
            return cached

    # 3. 网络
    fresh = _fetch_from_network()
    if fresh is not None:
        _save_to_disk(fresh)
        _memory_cache = fresh
        _memory_cache_ts = now
        return fresh

    # 4. ed期disk作为最后兜底
    p = _cache_path()
    if p.exists():
        try:
            with open(p, "r", encoding="utf-8") as f:
                payload = json.load(f)
            stale = [ModelInfo(**m) for m in payload.get("models", [])]
            if stale:
                logger.warning(
                    f"[OpenRouterCatalog] 网络failed，降级使用ed期cache（{len(stale)} 个）"
                )
                _memory_cache = stale
                _memory_cache_ts = now
                return stale
        except Exception:
            pass

    # 5. 完全没有
    return []


def find_model(query: str) -> Optional[ModelInfo]:
    """精确/前缀匹配一个模型

    匹配优先级：
      1. 完整 id 精确匹配         ("moonshotai/kimi-k2.6")
      2. short_name 精确匹配      ("kimi-k2.6")
      3. id 前缀/子串（unique命中）
    """
    if not query:
        return None
    q = query.strip()
    models = get_openrouter_models()
    if not models:
        return None

    # 1. 完整 id 完全匹配
    for m in models:
        if m.id == q:
            return m
    # 2. short_name 精确匹配
    for m in models:
        if m.short_name == q:
            return m
    # 3. 子串匹配（包括 case-insensitive）
    ql = q.lower()
    hits = [m for m in models if ql in m.id.lower()]
    if len(hits) == 1:
        return hits[0]
    # 多个命中时return None，让call方用 search_models 交互
    return None


def search_models(
    query: str,
    *,
    limit: int = 20,
    provider: str = "",
    only_tools: bool = False,
    only_free: bool = False,
) -> List[ModelInfo]:
    """模糊search模型（按 id/name/description）

    Args:
        query: 关key词；Nonestringreturn前 limit 个
        limit: 最多return多少个
        provider: 只return指定 provider（如 "anthropic"）
        only_tools: 只returnsupport tools 's模型（Agent 主用）
        only_free: 只return :free 定价's模型
    """
    models = get_openrouter_models()
    if not models:
        return []

    results: List[ModelInfo] = []
    ql = (query or "").strip().lower()
    for m in models:
        if provider and m.provider != provider:
            continue
        if only_tools and not m.supports_tools:
            continue
        if only_free and not m.is_free:
            continue
        if ql:
            if (ql not in m.id.lower()
                    and ql not in m.name.lower()
                    and ql not in m.description.lower()):
                continue
        results.append(m)

    # sort：tools-capable 优先，有定价's优先，context_length 降序
    results.sort(
        key=lambda m: (
            not m.supports_tools,   # False 排前
            not m.has_cost_data(),  # False 排前
            -m.context_length,
        )
    )
    return results[:limit]


def list_providers() -> List[str]:
    """column出所有 OpenRouter directory里出现ed's provider slug"""
    models = get_openrouter_models()
    seen = set()
    out: List[str] = []
    for m in models:
        if m.provider and m.provider not in seen:
            seen.add(m.provider)
            out.append(m.provider)
    return sorted(out)


__all__ = [
    "ModelInfo",
    "get_openrouter_models",
    "find_model",
    "search_models",
    "list_providers",
    "OPENROUTER_MODELS_URL",
]
