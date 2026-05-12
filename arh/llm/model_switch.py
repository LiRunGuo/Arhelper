"""
switch_model() - complete model switching pipeline

Reference hermes-agent/hermes_cli/model_switch.py design:
- Parse flags (--global / --provider / --base-url / --api-key)
- Alias resolution (MODEL_ALIASES / PROVIDER_ALIASES)
- Provider resolution (resolve_provider_full)
- Credential resolution (multi-source api_key)
- base_url resolution (multi-source base_url)
- Model name normalization (normalize_model_for_provider)
- Create new provider instance
- Inject into AgentRuntime
- Persist (write to config.yaml when --global)

Differences from hermes:
- ARH doesn't have codex_responses transport (not supported yet)
- ARH's provider instances need injection into AgentRuntime (hermes rebuilds in run_agent)
- ARH uses runtime_override for in-process persistence, config.yaml for cross-process persistence
"""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


# ===========================================================================
# Data structures
# ===========================================================================

@dataclass
class ModelSwitchResult:
    """Model switch result"""
    success: bool
    provider_id: str = ""
    model_id: str = ""
    base_url: str = ""
    api_key: str = ""
    transport: str = "openai_chat"
    error: str = ""
    warning: str = ""
    resolved_via_alias: str = ""      # if resolved via alias, record original alias
    provider_changed: bool = False
    is_global: bool = False


# ===========================================================================
# Flag parsing
# ===========================================================================

def parse_model_flags(raw_args: str) -> Tuple[str, str, str, str, bool]:
    """Parse /model command arguments

    Returns:
        (model_input, explicit_provider, explicit_base_url, explicit_api_key, is_global)
    """
    is_global = False
    explicit_provider = ""
    explicit_base_url = ""
    explicit_api_key = ""

    try:
        tokens = shlex.split(raw_args)
    except ValueError:
        # shlex parsing failed (e.g., unmatched quotes): simple split
        tokens = raw_args.split()

    filtered: List[str] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t == "--global":
            is_global = True
        elif t == "--provider" and i + 1 < len(tokens):
            explicit_provider = tokens[i + 1]
            i += 1
        elif t == "--base-url" and i + 1 < len(tokens):
            explicit_base_url = tokens[i + 1]
            i += 1
        elif t == "--api-key" and i + 1 < len(tokens):
            explicit_api_key = tokens[i + 1]
            i += 1
        else:
            filtered.append(t)
        i += 1

    model_input = " ".join(filtered).strip()
    return (model_input, explicit_provider, explicit_base_url, explicit_api_key, is_global)


# ===========================================================================
# Alias resolution
# ===========================================================================

def resolve_model_alias(target: str) -> Optional[Tuple[str, str]]:
    """Resolve model alias

    Priority: user config model_aliases: → built-in MODEL_ALIASES

    Args:
        target: model name input by user (e.g., "sonnet")

    Returns:
        (provider_id, model_id) or None
    """
    from arh.llm.providers_def import MODEL_ALIASES, get_user_model_aliases

    key = target.strip().lower()

    # 1. User config alias (high priority)
    user_aliases = get_user_model_aliases()
    user_entry = user_aliases.get(key)
    if user_entry is not None:
        return (user_entry[0], user_entry[1])

    # 2. Built-in alias
    alias = MODEL_ALIASES.get(key)
    if alias is not None:
        return alias

    return None


def resolve_provider_model_format(target: str) -> Optional[Tuple[str, str]]:
    """Parse "provider/model" format

    Args:
        target: e.g., "openrouter/deepseek-r1" or "anthropic/claude-sonnet-4"

    Returns:
        (provider_id, model_id) or None
    """
    if "/" not in target or target.startswith("/"):
        return None

    # Only process when contains exactly one / and not a URL
    parts = target.split("/", 1)
    if len(parts) != 2:
        return None

    provider_part, model_part = parts
    # Ignore inputs that look like URLs (e.g., http://...)
    if provider_part in ("http:", "https:"):
        return None

    return (provider_part, model_part)


# ===========================================================================
# Core switching pipeline
# ===========================================================================

async def switch_model(
    target: str,
    provider: str = "",
    base_url: str = "",
    api_key: str = "",
    persist: bool = False,
    runtime: Any = None,
) -> ModelSwitchResult:
    """Complete model switching pipeline

    Args:
        target: model name or alias (e.g., "sonnet", "openrouter/deepseek-r1")
        provider: explicit provider (--provider flag)
        base_url: explicit base_url (--base-url flag)
        api_key: explicit api_key (--api-key flag)
        persist: whether to persist to config.yaml (--global flag)
        runtime: AgentRuntime instance (for injecting new provider)

    Returns:
        ModelSwitchResult
    """
    from arh.llm.providers_def import (
        resolve_provider_full,
        resolve_api_key,
        resolve_base_url,
        normalize_model_for_provider,
        normalize_provider,
        build_provider_config,
        resolve_provider_class,
        get_user_model_aliases,
        _BUILTIN_PROVIDERS,
    )
    from arh.llm.runtime_override import get_runtime_override
    from arh.core.config import get_config

    # Current configuration
    try:
        config = get_config()
        current_provider = config.llm.provider
        current_model = config.llm.model
    except Exception:
        current_provider = "openai"
        current_model = "gpt-3.5-turbo"

    resolved_alias = ""
    new_model = target.strip()
    new_provider = provider.strip()
    alias_base_url = ""  # User config alias may carry base_url

    # ================================================================
    # 1. Parse target: check model_aliases (user config -> built-in)
    # ================================================================
    model_alias_result = resolve_model_alias(new_model)
    if model_alias_result is not None:
        alias_provider, alias_model = model_alias_result
        resolved_alias = new_model
        new_model = alias_model
        if not new_provider:
            new_provider = alias_provider

        # check if user config alias carries base_url
        user_aliases = get_user_model_aliases()
        user_entry = user_aliases.get(resolved_alias.lower())
        if user_entry is not None and len(user_entry) >= 3 and user_entry[2]:
            alias_base_url = user_entry[2]

        logger.info(
            f"[ModelSwitch] alias resolution: {resolved_alias} -> "
            f"{alias_provider}/{alias_model}"
        )

    # ================================================================
    # 2. Parse provider/model format
    # ================================================================
    if not resolved_alias:
        provider_model_result = resolve_provider_model_format(new_model)
        if provider_model_result is not None:
            pm_provider, pm_model = provider_model_result
            new_model = pm_model
            if not new_provider:
                new_provider = pm_provider
            logger.info(
                f"[ModelSwitch] provider/model format: {pm_provider}/{pm_model}"
            )

    # ================================================================
    # 3. Determine provider: explicit -> infer from model -> current provider
    # ================================================================
    if not new_provider:
        new_provider = current_provider

    # Alias normalization
    new_provider = normalize_provider(new_provider)

    # ================================================================
    # 4. Build ProviderDef: resolve_provider_full()
    # ================================================================
    pdef = resolve_provider_full(new_provider)
    if pdef is None:
        return ModelSwitchResult(
            success=False,
            error=f"Provider not found: '{new_provider}'.""
                  f"Check /model list or /model search <key>",
        )

    provider_changed = (pdef.id != current_provider)

    # ================================================================
    # 5. Parse credentials: explicit api_key -> config -> env vars
    # ================================================================
    resolved_key = resolve_api_key(pdef, api_key)

    # ================================================================
    # 6. Parse base_url: explicit -> alias carries -> provider default -> env var
    # ================================================================
    # Alias-carried base_url (e.g., local -> ollama + base_url in user config) priority
    # Lower than explicit --base-url, higher than provider default
    effective_base_url = base_url or alias_base_url
    resolved_base = resolve_base_url(pdef, effective_base_url)

    # ================================================================
    # 7. Model name normalization
    # ================================================================
    norm_model = normalize_model_for_provider(new_model, pdef.id)

    # ================================================================
    # 8. Supplement model info from OpenRouter / models.dev catalog (if found)
    # ================================================================
    info_text_parts: List[str] = []
    model_info = None

    # Try to find from models_catalog
    try:
        from arh.llm.models_catalog import find_model, get_model_info
        # first search by provider/model
        model_info = get_model_info(pdef.id, norm_model)
        if model_info is None and "/" in norm_model:
            # Aggregator may use full id
            model_info = find_model(norm_model)
        if model_info is None:
            # Pure name search
            model_info = find_model(norm_model)
    except Exception:
        pass

    # Try to find from OpenRouter catalog
    if model_info is None:
        try:
            from arh.llm.openrouter_catalog import find_model as or_find
            or_info = or_find(norm_model)
            if or_info is not None:
                model_info = or_info
        except Exception:
            pass

    if model_info is not None:
        ctx = getattr(model_info, 'context_length', 0) or 0
        if ctx:
            info_text_parts.append(f"Context: {ctx:,} tokens")
        cost = model_info.format_cost()
        if cost and cost not in ("free", "unknown"):
            info_text_parts.append(f"Cost: {cost}")
        caps = model_info.format_capabilities()
        if caps and caps != "-":
            info_text_parts.append(f"Capabilities: {caps}")
        if hasattr(model_info, 'supports_tools') and not model_info.supports_tools:
            info_text_parts.append(
                "WARNING: This model does not support tool-calling, Agent functionality may be unavailable"
            )

    # ================================================================
    # 9. Create new provider instance (if runtime available)
    # ================================================================
    if runtime is not None:
        try:
            provider_config = build_provider_config(
                provider_id=pdef.id,
                model_id=norm_model,
                api_key=resolved_key,
                base_url=resolved_base,
            )

            # Select provider class based on transport + provider_id
            provider_cls = resolve_provider_class(pdef.transport, pdef.id)

            if provider_cls is not None:
                new_provider_instance = provider_cls(provider_config)
                # Inject into runtime
                if hasattr(runtime, 'swap_provider'):
                    runtime.swap_provider(new_provider_instance, pdef.id, norm_model)
                    logger.info(
                        f"[ModelSwitch] Injected new provider: "
                        f"{pdef.id}/{norm_model} (transport={pdef.transport}, "
                        f"class={provider_cls.__name__})"
                    )
                # Invalidate cache after model switch: old (provider, model) instances no longer used,
                # Let other concurrent scenarios without _active_provider also use new config
                try:
                    from arh.llm.provider_cache import invalidate as invalidate_provider_cache
                    invalidate_provider_cache()
                except Exception:
                    pass
            else:
                logger.warning(
                    f"[ModelSwitch] Provider class not found: {pdef.id} "
                    f"(transport={pdef.transport}), only update config"
                )
        except Exception as e:
            logger.warning(f"[ModelSwitch] Provider instance creation/injection failed: {e}")

    # ================================================================
    # 10. Update RuntimeOverride (effective immediately in this process)
    # ================================================================
    try:
        ov = get_runtime_override()
        ov.set("model", norm_model)
        ov.set("provider", pdef.id)
        if resolved_base:
            ov.set("base_url", resolved_base)
        ov.save()
    except Exception as e:
        logger.warning(f"[ModelSwitch] runtime_override save failed: {e}")

    # ================================================================
    # 11. Persist (if --global)
    # ================================================================
    persisted_msg = "(session only -- add --global to persist)"
    if persist:
        try:
            from arh.core.app import _persist_config_value
            _persist_config_value("llm.model", norm_model)
            _persist_config_value("llm.provider", pdef.id)
            if resolved_base:
                _persist_config_value("llm.base_url", resolved_base)
            persisted_msg = "Written to config.yaml (--global)"
        except Exception as e:
            persisted_msg = f"Persistence failed (effective in this session only): {e}"

    # ================================================================
    # Build result
    # ================================================================
    result = ModelSwitchResult(
        success=True,
        provider_id=pdef.id,
        model_id=norm_model,
        base_url=resolved_base,
        api_key=resolved_key[:8] + "..." if len(resolved_key) > 8 else resolved_key,
        transport=pdef.transport,
        resolved_via_alias=resolved_alias,
        provider_changed=provider_changed,
        is_global=persist,
    )

    # Build user-friendly message
    info_lines = [
        f"Model switched: {pdef.id}/{norm_model}",
    ]
    if info_text_parts:
        info_lines.extend(f"  {p}" for p in info_text_parts)
    info_lines.append(f"  {persisted_msg}")
    result.info_text = "\n".join(info_lines)  # type: ignore[attr-defined]

    return result


# ===========================================================================
# List/search subcommands
# ===========================================================================

def list_models(provider: str = "", limit: int = 20) -> str:
    """List models (/model list [provider])

    Args:
        provider: filter provider (optional)
        limit: maximum return count

    Returns:
        formatted string
    """
    from arh.llm.providers_def import list_builtin_providers

    if not provider:
        # list all built-in providers
        lines = ["available providers："]
        for p in list_builtin_providers():
            key_hint = ""
            if p.api_key_env_vars:
                key_hint = f" (env: {p.api_key_env_vars[0]})"
            agg = " [aggregator]" if p.is_aggregator else ""
            url_hint = f" @ {p.base_url}" if p.base_url else ""
            lines.append(f"  {p.id:<14} {p.name}{agg}{key_hint}{url_hint}")
        lines.append("")
        lines.append("Use /model list <provider> to view model list")
        return "\n".join(lines)

    # list models for specified provider
    # try models.dev
    try:
        from arh.llm.models_catalog import list_provider_models, get_models_dev
        models = list_provider_models(provider)
        if models:
            lines = [f"**{provider} models** ({len(models)} total):"]
            for m_id in models[:limit]:
                lines.append(f"  {m_id}")
            if len(models) > limit:
                lines.append(f"  ...  {len(models) - limit} more")
            return "\n".join(lines)
    except Exception:
        pass

    # try OpenRouter
    try:
        from arh.llm.openrouter_catalog import search_models
        picks = search_models("", provider=provider, only_tools=True, limit=limit)
        if picks:
            lines = [f"**{provider} candidate models** (tools supported):"]
            for m in picks:
                ctx_str = f"{m.context_length // 1000}K" if m.context_length else "?"
                lines.append(f"  {m.id} · ctx={ctx_str} · {m.format_cost()}")
            return "\n".join(lines)
    except Exception:
        pass

    return f"Model list for provider '{provider}' not found. Try /model search <key>"


def search_models_cmd(query: str, limit: int = 15) -> str:
    """Search models (/model search <keyword>)

    Args:
        query: search keyword
        limit: maximum return count

    Returns:
        formatted string
    """
    if not query.strip():
        return "Usage: /model search <keyword> e.g., /model search kimi"

    # search models.dev first
    try:
        from arh.llm.models_catalog import search_models as md_search
        results = md_search(query, limit=limit)
        if results:
            lines = [f"**Search  '{query}' results**（models.dev）："]
            for m in results:
                tools = "T" if m.supports_tools else "-"
                vis = "V" if m.supports_vision else "-"
                ctx_str = f"{m.context_length // 1000}K" if m.context_length else "?"
                lines.append(
                    f"  [{tools}{vis}] {m.provider}/{m.id} · ctx={ctx_str} · {m.format_cost()}"
                )
            return "\n".join(lines)
    except Exception:
        pass

    # fall back to OpenRouter
    try:
        from arh.llm.openrouter_catalog import search_models as or_search
        picks = or_search(query, limit=limit)
        if picks:
            lines = [f"**Search  '{query}' results**（OpenRouter）："]
            for m in picks:
                ctx_str = f"{m.context_length // 1000}K" if m.context_length else "?"
                tools = "T" if m.supports_tools else "-"
                vis = "V" if m.supports_vision else "-"
                lines.append(
                    f"  [{tools}{vis}] {m.id} · ctx={ctx_str} · {m.format_cost()}"
                )
            return "\n".join(lines)
    except Exception:
        pass

    return f"No models matching '{query}'"


__all__ = [
    "ModelSwitchResult",
    "switch_model",
    "parse_model_flags",
    "resolve_model_alias",
    "resolve_provider_model_format",
    "list_models",
    "search_models_cmd",
]
