"""
switch_model() — 完整模型切换管道

参考 hermes-agent/hermes_cli/model_switch.py 的设计：
- 解析 flag（--global / --provider / --base-url / --api-key）
- 别名解析（MODEL_ALIASES / PROVIDER_ALIASES）
- provider 解析（resolve_provider_full）
- 凭证解析（多源 api_key）
- base_url 解析（多源 base_url）
- 模型名归一化（normalize_model_for_provider）
- 创建新 provider 实例
- 注入到 AgentRuntime
- 持久化（--global 时写 config.yaml）

与 hermes 的差异：
- ARH 没有 codex_responses transport（暂不支持）
- ARH 的 provider 实例需要注入到 AgentRuntime（hermes 的在 run_agent 中重建）
- ARH 用 runtime_override 做进程内持久化，config.yaml 做跨进程持久化
"""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


# ===========================================================================
# 数据结构
# ===========================================================================

@dataclass
class ModelSwitchResult:
    """模型切换结果"""
    success: bool
    provider_id: str = ""
    model_id: str = ""
    base_url: str = ""
    api_key: str = ""
    transport: str = "openai_chat"
    error: str = ""
    warning: str = ""
    resolved_via_alias: str = ""      # 如果通过别名解析，记录原始别名
    provider_changed: bool = False
    is_global: bool = False


# ===========================================================================
# Flag 解析
# ===========================================================================

def parse_model_flags(raw_args: str) -> Tuple[str, str, str, str, bool]:
    """解析 /model 命令的参数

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
        # shlex 解析失败（如不匹配的引号）：简单 split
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
# 别名解析
# ===========================================================================

def resolve_model_alias(target: str) -> Optional[Tuple[str, str]]:
    """解析模型别名

    优先级：用户 config model_aliases: → 内建 MODEL_ALIASES

    Args:
        target: 用户输入的模型名（如 "sonnet"）

    Returns:
        (provider_id, model_id) 或 None
    """
    from arh.llm.providers_def import MODEL_ALIASES, get_user_model_aliases

    key = target.strip().lower()

    # 1. 用户 config 别名（优先级高）
    user_aliases = get_user_model_aliases()
    user_entry = user_aliases.get(key)
    if user_entry is not None:
        return (user_entry[0], user_entry[1])

    # 2. 内建别名
    alias = MODEL_ALIASES.get(key)
    if alias is not None:
        return alias

    return None


def resolve_provider_model_format(target: str) -> Optional[Tuple[str, str]]:
    """解析 "provider/model" 格式

    Args:
        target: 如 "openrouter/deepseek-r1" 或 "anthropic/claude-sonnet-4"

    Returns:
        (provider_id, model_id) 或 None
    """
    if "/" not in target or target.startswith("/"):
        return None

    # 只有包含恰好一个 / 且不是 URL 的情况才处理
    parts = target.split("/", 1)
    if len(parts) != 2:
        return None

    provider_part, model_part = parts
    # 忽略看起来像 URL 的输入（如 http://...）
    if provider_part in ("http:", "https:"):
        return None

    return (provider_part, model_part)


# ===========================================================================
# 核心切换管道
# ===========================================================================

async def switch_model(
    target: str,
    provider: str = "",
    base_url: str = "",
    api_key: str = "",
    persist: bool = False,
    runtime: Any = None,
) -> ModelSwitchResult:
    """完整模型切换管道

    Args:
        target: 模型名或别名（如 "sonnet", "openrouter/deepseek-r1"）
        provider: 显式 provider（--provider flag）
        base_url: 显式 base_url（--base-url flag）
        api_key: 显式 api_key（--api-key flag）
        persist: 是否持久化到 config.yaml（--global flag）
        runtime: AgentRuntime 实例（用于注入新 provider）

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

    # 当前配置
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
    alias_base_url = ""  # 用户 config 别名可能携带 base_url

    # ================================================================
    # 1. 解析 target：检查 model_aliases（用户 config → 内建）
    # ================================================================
    model_alias_result = resolve_model_alias(new_model)
    if model_alias_result is not None:
        alias_provider, alias_model = model_alias_result
        resolved_alias = new_model
        new_model = alias_model
        if not new_provider:
            new_provider = alias_provider

        # 检查用户 config 别名是否携带 base_url
        user_aliases = get_user_model_aliases()
        user_entry = user_aliases.get(resolved_alias.lower())
        if user_entry is not None and len(user_entry) >= 3 and user_entry[2]:
            alias_base_url = user_entry[2]

        logger.info(
            f"[ModelSwitch] 别名解析: {resolved_alias} -> "
            f"{alias_provider}/{alias_model}"
        )

    # ================================================================
    # 2. 解析 provider/model 格式
    # ================================================================
    if not resolved_alias:
        provider_model_result = resolve_provider_model_format(new_model)
        if provider_model_result is not None:
            pm_provider, pm_model = provider_model_result
            new_model = pm_model
            if not new_provider:
                new_provider = pm_provider
            logger.info(
                f"[ModelSwitch] provider/model 格式: {pm_provider}/{pm_model}"
            )

    # ================================================================
    # 3. 确定 provider：显式 → 从 model 推断 → 当前 provider
    # ================================================================
    if not new_provider:
        new_provider = current_provider

    # 别名归一化
    new_provider = normalize_provider(new_provider)

    # ================================================================
    # 4. 构建 ProviderDef：resolve_provider_full()
    # ================================================================
    pdef = resolve_provider_full(new_provider)
    if pdef is None:
        return ModelSwitchResult(
            success=False,
            error=f"未找到 provider '{new_provider}'。"
                  f"检查 /model list 或 /model search <key>",
        )

    provider_changed = (pdef.id != current_provider)

    # ================================================================
    # 5. 解析凭证：显式 api_key → config → env vars
    # ================================================================
    resolved_key = resolve_api_key(pdef, api_key)

    # ================================================================
    # 6. 解析 base_url：显式 → 别名携带 → provider 默认 → env var
    # ================================================================
    # 别名携带的 base_url（如用户 config 中 local → ollama + base_url）优先级
    # 低于显式 --base-url，高于 provider 默认
    effective_base_url = base_url or alias_base_url
    resolved_base = resolve_base_url(pdef, effective_base_url)

    # ================================================================
    # 7. 模型名归一化
    # ================================================================
    norm_model = normalize_model_for_provider(new_model, pdef.id)

    # ================================================================
    # 8. 从 OpenRouter / models.dev 目录补充模型信息（如果能找到）
    # ================================================================
    info_text_parts: List[str] = []
    model_info = None

    # 尝试从 models_catalog 查找
    try:
        from arh.llm.models_catalog import find_model, get_model_info
        # 先按 provider/model 查找
        model_info = get_model_info(pdef.id, norm_model)
        if model_info is None and "/" in norm_model:
            # 聚合器上可能用完整 id
            model_info = find_model(norm_model)
        if model_info is None:
            # 纯名查找
            model_info = find_model(norm_model)
    except Exception:
        pass

    # 尝试从 OpenRouter 目录查找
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
                "WARNING: 此模型不支持 tool-calling，Agent 功能可能不可用"
            )

    # ================================================================
    # 9. 创建新 provider 实例（如果 runtime 可用）
    # ================================================================
    if runtime is not None:
        try:
            provider_config = build_provider_config(
                provider_id=pdef.id,
                model_id=norm_model,
                api_key=resolved_key,
                base_url=resolved_base,
            )

            # 根据 transport + provider_id 选择 provider 类
            provider_cls = resolve_provider_class(pdef.transport, pdef.id)

            if provider_cls is not None:
                new_provider_instance = provider_cls(provider_config)
                # 注入到 runtime
                if hasattr(runtime, 'swap_provider'):
                    runtime.swap_provider(new_provider_instance, pdef.id, norm_model)
                    logger.info(
                        f"[ModelSwitch] 已注入新 provider: "
                        f"{pdef.id}/{norm_model} (transport={pdef.transport}, "
                        f"class={provider_cls.__name__})"
                    )
                # 切模型后失效缓存：旧 (provider, model) 的实例不再使用，
                # 让其它无 _active_provider 的并发场景也用新配置
                try:
                    from arh.llm.provider_cache import invalidate as invalidate_provider_cache
                    invalidate_provider_cache()
                except Exception:
                    pass
            else:
                logger.warning(
                    f"[ModelSwitch] 未找到 provider 类: {pdef.id} "
                    f"(transport={pdef.transport})，仅更新配置"
                )
        except Exception as e:
            logger.warning(f"[ModelSwitch] provider 实例创建/注入失败: {e}")

    # ================================================================
    # 10. 更新 RuntimeOverride（本进程立刻生效）
    # ================================================================
    try:
        ov = get_runtime_override()
        ov.set("model", norm_model)
        ov.set("provider", pdef.id)
        if resolved_base:
            ov.set("base_url", resolved_base)
        ov.save()
    except Exception as e:
        logger.warning(f"[ModelSwitch] runtime_override 保存失败: {e}")

    # ================================================================
    # 11. 持久化（如果 --global）
    # ================================================================
    persisted_msg = "(session only -- 加 --global 持久化)"
    if persist:
        try:
            from arh.core.app import _persist_config_value
            _persist_config_value("llm.model", norm_model)
            _persist_config_value("llm.provider", pdef.id)
            if resolved_base:
                _persist_config_value("llm.base_url", resolved_base)
            persisted_msg = "已写入 config.yaml (--global)"
        except Exception as e:
            persisted_msg = f"持久化失败（仅本次会话生效）：{e}"

    # ================================================================
    # 构建结果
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

    # 构建用户友好的信息
    info_lines = [
        f"已切换模型: {pdef.id}/{norm_model}",
    ]
    if info_text_parts:
        info_lines.extend(f"  {p}" for p in info_text_parts)
    info_lines.append(f"  {persisted_msg}")
    result.info_text = "\n".join(info_lines)  # type: ignore[attr-defined]

    return result


# ===========================================================================
# 列表/搜索子命令
# ===========================================================================

def list_models(provider: str = "", limit: int = 20) -> str:
    """列出模型（/model list [provider]）

    Args:
        provider: 过滤 provider（可选）
        limit: 最大返回数

    Returns:
        格式化的字符串
    """
    from arh.llm.providers_def import list_builtin_providers

    if not provider:
        # 列出所有内建 providers
        lines = ["可用 providers："]
        for p in list_builtin_providers():
            key_hint = ""
            if p.api_key_env_vars:
                key_hint = f" (env: {p.api_key_env_vars[0]})"
            agg = " [aggregator]" if p.is_aggregator else ""
            url_hint = f" @ {p.base_url}" if p.base_url else ""
            lines.append(f"  {p.id:<14} {p.name}{agg}{key_hint}{url_hint}")
        lines.append("")
        lines.append("用 /model list <provider> 查看模型列表")
        return "\n".join(lines)

    # 列出指定 provider 的模型
    # 尝试 models.dev
    try:
        from arh.llm.models_catalog import list_provider_models, get_models_dev
        models = list_provider_models(provider)
        if models:
            lines = [f"**{provider} 的模型**（{len(models)} 个）："]
            for m_id in models[:limit]:
                lines.append(f"  {m_id}")
            if len(models) > limit:
                lines.append(f"  ... 还有 {len(models) - limit} 个")
            return "\n".join(lines)
    except Exception:
        pass

    # 尝试 OpenRouter
    try:
        from arh.llm.openrouter_catalog import search_models
        picks = search_models("", provider=provider, only_tools=True, limit=limit)
        if picks:
            lines = [f"**{provider} 的候选模型**（支持 tools）："]
            for m in picks:
                ctx_str = f"{m.context_length // 1000}K" if m.context_length else "?"
                lines.append(f"  {m.id} · ctx={ctx_str} · {m.format_cost()}")
            return "\n".join(lines)
    except Exception:
        pass

    return f"未找到 provider '{provider}' 的模型列表。试 /model search <key>"


def search_models_cmd(query: str, limit: int = 15) -> str:
    """搜索模型（/model search <keyword>）

    Args:
        query: 搜索关键词
        limit: 最大返回数

    Returns:
        格式化的字符串
    """
    if not query.strip():
        return "用法：/model search <keyword> 例：/model search kimi"

    # 先搜 models.dev
    try:
        from arh.llm.models_catalog import search_models as md_search
        results = md_search(query, limit=limit)
        if results:
            lines = [f"**搜索 '{query}' 结果**（models.dev）："]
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

    # 回退到 OpenRouter
    try:
        from arh.llm.openrouter_catalog import search_models as or_search
        picks = or_search(query, limit=limit)
        if picks:
            lines = [f"**搜索 '{query}' 结果**（OpenRouter）："]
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

    return f"没有匹配 '{query}' 的模型"


__all__ = [
    "ModelSwitchResult",
    "switch_model",
    "parse_model_flags",
    "resolve_model_alias",
    "resolve_provider_model_format",
    "list_models",
    "search_models_cmd",
]
