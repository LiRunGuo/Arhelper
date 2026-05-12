"""
Provider 定义system — ARH 's provider 身份单一事实源

参考 hermes-agent/hermes_cli/providers.py 's design：
- ProviderOverlay：ARH 补充's provider 元数据（transport/auth/base_url 等）
- ProviderDef：merge后's完整 provider 定义
- PROVIDER_ALIASES：80+ 个短名map
- MODEL_ALIASES：常用模型别名
- resolve_provider_full()：完整parse管道（别名归一化 → 内建find → 用户 config find）

三层merge (reference hermes 's models.dev → overlay → user config）：
1. 内建 provider columntable（_BUILTIN_PROVIDERS）— 等价于 models.dev + hermes overlay merge
2. 用户 config providers: 段（optional覆盖）
3. 环境变量（最高优先级）
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


# ===========================================================================
# 数据结构
# ===========================================================================

@dataclass(frozen=True)
class ProviderOverlay:
    """ARH 补充's provider 元数据

    对应 hermes 's HermesOverlay，但内建to _BUILTIN_PROVIDERS 中，
    not单独维护 overlay table（ARH 's provider count少，merge更简洁）。
    """
    transport: str = "openai_chat"          # openai_chat | anthropic_messages
    is_aggregator: bool = False
    auth_type: str = "api_key"              # api_key | oauth
    extra_env_vars: Tuple[str, ...] = ()    # 额外 env vars（models.dev not跟踪's）
    base_url_override: str = ""             # 强制覆盖 base_url
    base_url_env_var: str = ""              # 用户自定义 base_url 's env var


@dataclass
class ProviderDef:
    """完整 provider 定义（merge后）

    对应 hermes 's ProviderDef，is provider 身份's最终形态。
    """
    id: str
    name: str
    transport: str                          # openai_chat | anthropic_messages
    api_key_env_vars: Tuple[str, ...]       # 所有要check's env var
    base_url: str = ""
    base_url_env_var: str = ""
    is_aggregator: bool = False
    auth_type: str = "api_key"
    doc: str = ""
    source: str = "builtin"                 # builtin | user-config


# ===========================================================================
# 内建 provider columntable（20+ 个）
# ===========================================================================

_BUILTIN_PROVIDERS: Dict[str, ProviderDef] = {
    "openai": ProviderDef(
        id="openai",
        name="OpenAI",
        transport="openai_chat",
        api_key_env_vars=("OPENAI_API_KEY",),
        base_url="https://api.openai.com/v1",
    ),
    "anthropic": ProviderDef(
        id="anthropic",
        name="Anthropic",
        transport="anthropic_messages",
        api_key_env_vars=("ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"),
        base_url="https://api.anthropic.com",
    ),
    "ollama": ProviderDef(
        id="ollama",
        name="Ollama",
        transport="openai_chat",
        api_key_env_vars=(),
        base_url="http://localhost:11434/v1",
    ),
    "deepseek": ProviderDef(
        id="deepseek",
        name="DeepSeek",
        transport="openai_chat",
        api_key_env_vars=("DEEPSEEK_API_KEY",),
        base_url="https://api.deepseek.com",
        base_url_env_var="DEEPSEEK_BASE_URL",
    ),
    "qwen": ProviderDef(
        id="qwen",
        name="Qwen (Alibaba)",
        transport="openai_chat",
        api_key_env_vars=("DASHSCOPE_API_KEY",),
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        base_url_env_var="DASHSCOPE_BASE_URL",
    ),
    "openrouter": ProviderDef(
        id="openrouter",
        name="OpenRouter",
        transport="openai_chat",
        api_key_env_vars=("OPENROUTER_API_KEY", "OPENAI_API_KEY"),
        base_url="https://openrouter.ai/api/v1",
        is_aggregator=True,
        base_url_env_var="OPENROUTER_BASE_URL",
    ),
    "zai": ProviderDef(
        id="zai",
        name="Z.AI (GLM)",
        transport="openai_chat",
        api_key_env_vars=("ZAI_API_KEY", "GLM_API_KEY", "Z_AI_API_KEY"),
        base_url="https://open.bigmodel.cn/api/paas/v4",
        base_url_env_var="GLM_BASE_URL",
    ),
    "kimi": ProviderDef(
        id="kimi",
        name="Kimi (Moonshot)",
        transport="openai_chat",
        api_key_env_vars=("MOONSHOT_API_KEY", "KIMI_API_KEY"),
        base_url="https://api.moonshot.cn/v1",
        base_url_env_var="KIMI_BASE_URL",
    ),
    "minimax": ProviderDef(
        id="minimax",
        name="MiniMax",
        transport="anthropic_messages",
        api_key_env_vars=("MINIMAX_API_KEY",),
        base_url="https://api.minimax.chat/v1",
        base_url_env_var="MINIMAX_BASE_URL",
    ),
    "xai": ProviderDef(
        id="xai",
        name="xAI (Grok)",
        transport="openai_chat",
        api_key_env_vars=("XAI_API_KEY",),
        base_url="https://api.x.ai/v1",
        base_url_env_var="XAI_BASE_URL",
    ),
    "nvidia": ProviderDef(
        id="nvidia",
        name="NVIDIA NIM",
        transport="openai_chat",
        api_key_env_vars=("NVIDIA_API_KEY",),
        base_url="https://integrate.api.nvidia.com/v1",
        base_url_env_var="NVIDIA_BASE_URL",
    ),
    "xiaomi": ProviderDef(
        id="xiaomi",
        name="Xiaomi MiMo",
        transport="openai_chat",
        api_key_env_vars=("XIAOMI_API_KEY",),
        base_url="",
        base_url_env_var="XIAOMI_BASE_URL",
    ),
    "stepfun": ProviderDef(
        id="stepfun",
        name="StepFun",
        transport="openai_chat",
        api_key_env_vars=("STEPFUN_API_KEY",),
        base_url="https://api.stepfun.ai/step_plan/v1",
        base_url_env_var="STEPFUN_BASE_URL",
    ),
    "huggingface": ProviderDef(
        id="huggingface",
        name="HuggingFace",
        transport="openai_chat",
        api_key_env_vars=("HF_API_KEY",),
        base_url="",
        is_aggregator=True,
        base_url_env_var="HF_BASE_URL",
    ),
    "groq": ProviderDef(
        id="groq",
        name="Groq",
        transport="openai_chat",
        api_key_env_vars=("GROQ_API_KEY",),
        base_url="https://api.groq.com/openai/v1",
    ),
    "mistral": ProviderDef(
        id="mistral",
        name="Mistral",
        transport="openai_chat",
        api_key_env_vars=("MISTRAL_API_KEY",),
        base_url="https://api.mistral.ai/v1",
    ),
    "together": ProviderDef(
        id="together",
        name="Together AI",
        transport="openai_chat",
        api_key_env_vars=("TOGETHER_API_KEY",),
        base_url="https://api.together.xyz/v1",
        is_aggregator=True,
    ),
    "fireworks": ProviderDef(
        id="fireworks",
        name="Fireworks AI",
        transport="openai_chat",
        api_key_env_vars=("FIREWORKS_API_KEY",),
        base_url="https://api.fireworks.ai/inference/v1",
    ),
    "perplexity": ProviderDef(
        id="perplexity",
        name="Perplexity",
        transport="openai_chat",
        api_key_env_vars=("PERPLEXITY_API_KEY",),
        base_url="https://api.perplexity.ai",
    ),
    "azure": ProviderDef(
        id="azure",
        name="Azure OpenAI",
        transport="openai_chat",
        api_key_env_vars=("AZURE_OPENAI_API_KEY",),
        base_url="",
        base_url_env_var="AZURE_OPENAI_BASE_URL",
    ),
}


# ===========================================================================
# Provider 别名
# ===========================================================================

PROVIDER_ALIASES: Dict[str, str] = {
    # anthropic
    "claude": "anthropic",
    "claude-code": "anthropic",

    # zai / glm
    "glm": "zai",
    "zhipu": "zai",
    "z-ai": "zai",
    "z.ai": "zai",

    # kimi / moonshot
    "moonshot": "kimi",

    # xai
    "grok": "xai",
    "x-ai": "xai",
    "x.ai": "xai",

    # nvidia
    "nim": "nvidia",
    "nvidia-nim": "nvidia",

    # deepseek
    "ds": "deepseek",
    "deep-seek": "deepseek",

    # qwen / alibaba
    "ali": "qwen",
    "alibaba": "qwen",
    "dashscope": "qwen",
    "aliyun": "qwen",

    # huggingface
    "hf": "huggingface",
    "hugging-face": "huggingface",

    # stepfun
    "step": "stepfun",

    # xiaomi
    "mimo": "xiaomi",

    # together
    "together-ai": "together",
    "togetherai": "together",

    # fireworks
    "fireworks-ai": "fireworks",
    "fireworksai": "fireworks",

    # groq
    "groqcloud": "groq",

    # mistral
    "mistral-ai": "mistral",
    "mistralai": "mistral",

    # perplexity
    "pplx": "perplexity",

    # azure
    "azure-openai": "azure",

    # 本地
    "lmstudio": "ollama",
    "lm-studio": "ollama",
    "vllm": "ollama",
    "local": "ollama",
}


# ===========================================================================
# 模型别名
# ===========================================================================

MODEL_ALIASES: Dict[str, Tuple[str, str]] = {
    # -- Anthropic Claude --
    "sonnet":  ("anthropic", "claude-sonnet-4-20250514"),
    "opus":    ("anthropic", "claude-opus-4-20250514"),
    "haiku":   ("anthropic", "claude-haiku-3-5-20241022"),

    # -- OpenAI --
    "gpt4":    ("openai", "gpt-4"),
    "gpt4o":   ("openai", "gpt-4o"),
    "gpt4.1":  ("openai", "gpt-4.1"),
    "o3":      ("openai", "o3"),
    "o4-mini":  ("openai", "o4-mini"),

    # -- DeepSeek --
    "deepseek-r1": ("deepseek", "deepseek-reasoner"),
    "deepseek-v3": ("deepseek", "deepseek-chat"),

    # -- Qwen --
    "qwen-max":    ("qwen", "qwen-max"),
    "qwen-plus":   ("qwen", "qwen-plus"),
    "qwen-turbo":  ("qwen", "qwen-turbo"),

    # -- GLM / Z.AI --
    "glm-4":   ("zai", "glm-4"),
    "glm-4-plus": ("zai", "glm-4-plus"),

    # -- Kimi --
    "kimi-k2":  ("kimi", "kimi-k2"),

    # -- MiniMax --
    "minimax-m1": ("minimax", "MiniMax-M1"),

    # -- xAI --
    "grok-3":  ("xai", "grok-3"),
    "grok-4":  ("xai", "grok-4"),

    # -- Ollama --
    "llama3":   ("ollama", "llama3"),
    "qwen2.5":  ("ollama", "qwen2.5"),

    # -- Groq --
    "llama3-groq": ("groq", "llama-3.3-70b-versatile"),

    # -- Mistral --
    "mistral-large": ("mistral", "mistral-large-latest"),

    # -- OpenRouter（聚合器上's常用模型） --
    "gemini-2.5-pro": ("openrouter", "google/gemini-2.5-pro"),
}


# ===========================================================================
# 核心parsefunction
# ===========================================================================

def normalize_provider(name: str) -> str:
    """别名归一化：把用户input's短名/别名mapto canonical provider id

    notverify id isnot对应已知 provider。
    """
    key = name.strip().lower()
    return PROVIDER_ALIASES.get(key, key)


def get_builtin_provider(provider_id: str) -> Optional[ProviderDef]:
    """from内建columntablefind provider（用归一化后's id）

    Returns:
        ProviderDef or None
    """
    return _BUILTIN_PROVIDERS.get(provider_id)


def resolve_user_provider(
    name: str,
    user_config: Dict[str, Any],
) -> Optional[ProviderDef]:
    """from用户 config.yaml 's providers: 段parse provider

    support两种format：
    1. 简单 dict（UserProviderConfig format）：带 api_key, base_url, transport 等
    2. 旧format：带 key_env, api, url 等（兼容）

    Args:
        name: provider 名
        user_config: config.yaml 's providers: dict

    Returns:
        ProviderDef or None
    """
    if not user_config or not isinstance(user_config, dict):
        return None

    entry = user_config.get(name)
    if not isinstance(entry, dict):
        return None

    # 新formatfield（UserProviderConfig）
    api_key = entry.get("api_key", "") or ""
    api_url = entry.get("base_url", "") or entry.get("api", "") or entry.get("url", "") or ""
    transport = entry.get("transport", "openai_chat") or "openai_chat"
    display_name = entry.get("name", "") or name
    key_env = entry.get("key_env", "") or ""

    env_vars: List[str] = []
    if key_env:
        env_vars.append(key_env)

    # api_key 中's ${ENV_VAR} in config.py 's substitute_env_vars 中已替换
    # if api_key 非None且notis ${...} 形式，说明用户直接config key
    # 此时not需要 env var find

    return ProviderDef(
        id=name,
        name=display_name,
        transport=transport,
        api_key_env_vars=tuple(env_vars),
        base_url=api_url,
        is_aggregator=False,
        auth_type="api_key",
        source="user-config",
        doc=api_key[:4] + "..." if api_key and len(api_key) > 4 else "",
    )


def resolve_provider_full(
    name: str,
    user_providers: Optional[Dict[str, Any]] = None,
) -> Optional[ProviderDef]:
    """完整parse管道：别名归一化 → 内建find → 用户 config find

    这is provider parse's主入口（对应 hermes 's resolve_provider_full）。

    Args:
        name: provider 名or别名
        user_providers: config.yaml 's providers: dict（optional，默认from get_config() read）

    Returns:
        ProviderDef or None
    """
    canonical = normalize_provider(name)

    # 1. 内建 provider
    builtin = _BUILTIN_PROVIDERS.get(canonical)
    if builtin is not None:
        return builtin

    # 2. 用户 config（显式传入 or from get_config() read）
    providers = user_providers
    if providers is None:
        try:
            from arh.core.config import get_config
            config = get_config()
            providers = config.providers or {}
        except Exception:
            providers = {}

    if providers:
        # 用归一化名
        user_pdef = resolve_user_provider(canonical, providers)
        if user_pdef is not None:
            return user_pdef
        # 用原始名（别名可能没命中）
        original = name.strip().lower()
        if original != canonical:
            user_pdef = resolve_user_provider(original, providers)
            if user_pdef is not None:
                return user_pdef

    # 3. 未找to
    return None


def resolve_api_key(provider: ProviderDef, explicit_key: str = "") -> str:
    """多源凭证parse：显式 key → config → env vars

    Args:
        provider: 已parse's ProviderDef
        explicit_key: 用户显式传入's api_key（优先级最高）

    Returns:
        parseto's api_key（可能为Nonestring）
    """
    # 1. 显式 key
    if explicit_key:
        return explicit_key

    # 2. 逐个check env vars
    for env_var in provider.api_key_env_vars:
        val = os.environ.get(env_var, "")
        if val:
            return val

    # 3. Ollama 等not需要 key 's provider，return占位value
    if not provider.api_key_env_vars:
        if provider.id == "ollama":
            return "ollama"
        return ""

    return ""


def resolve_base_url(provider: ProviderDef, explicit_url: str = "") -> str:
    """多源 base_url parse：显式 → provider 默认 → env var

    Args:
        provider: 已parse's ProviderDef
        explicit_url: 用户显式传入's base_url（优先级最高）

    Returns:
        parseto's base_url（可能为Nonestring）
    """
    # 1. 显式 url
    if explicit_url:
        return explicit_url

    # 2. env var
    if provider.base_url_env_var:
        val = os.environ.get(provider.base_url_env_var, "")
        if val:
            return val

    # 3. provider 默认
    return provider.base_url


def normalize_model_for_provider(model_id: str, provider_id: str) -> str:
    """为指定 provider 归一化模型名

    process provider/model format（如 "openrouter/deepseek-r1"）：
    - for openrouter 等聚合器，保留 "vendor/model" format
    - for直连 provider，去掉 vendor 前缀只保留 model 名

    Args:
        model_id: 模型标识（可能含 provider 前缀）
        provider_id: 目标 provider

    Returns:
        归一化后's模型名
    """
    if "/" not in model_id:
        return model_id

    # 聚合器保留完整 "vendor/model" format
    pdef = _BUILTIN_PROVIDERS.get(provider_id)
    if pdef and pdef.is_aggregator:
        return model_id

    # 直连 provider：去掉 vendor 前缀
    # e.g. "anthropic/claude-sonnet-4" → "claude-sonnet-4"
    # 但 "deepseek/deepseek-chat" → "deepseek-chat"
    _, bare_model = model_id.split("/", 1)
    return bare_model


def build_provider_config(
    provider_id: str,
    model_id: str,
    api_key: str = "",
    base_url: str = "",
    user_providers: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """构建完整's provider config dict（用于instance化 BaseLLMProvider 子class）

    Args:
        provider_id: provider id
        model_id: 模型名
        api_key: 显式 api_key（优先级最高）
        base_url: 显式 base_url（优先级最高）
        user_providers: 用户 config providers: dict

    Returns:
        可直接传给 provider class构造function's config dict
    """
    from arh.core.config import get_config

    pdef = resolve_provider_full(provider_id, user_providers)
    if pdef is None:
        # 未知 provider：尽力构建
        return {
            "provider": provider_id,
            "model": model_id,
            "api_key": api_key,
            "base_url": base_url,
        }

    resolved_key = resolve_api_key(pdef, api_key)
    resolved_url = resolve_base_url(pdef, base_url)
    norm_model = normalize_model_for_provider(model_id, provider_id)

    # from config.yaml read默认温度等
    try:
        config = get_config()
        temperature = config.llm.temperature
        max_tokens = config.llm.max_tokens
    except Exception:
        temperature = 0.7
        max_tokens = 2048

    result = {
        "provider": provider_id,
        "model": norm_model,
        "api_key": resolved_key,
        "base_url": resolved_url,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    # from config 继承timeout等set
    try:
        config = get_config()
        result["stream"] = config.llm.stream
        result["first_chunk_timeout"] = config.llm.first_chunk_timeout
        result["idle_timeout"] = config.llm.idle_timeout
        result["hard_deadline"] = config.llm.hard_deadline
        result["connect_timeout"] = config.llm.connect_timeout
    except Exception:
        pass

    # RuntimeOverride 叠加
    try:
        from arh.llm.runtime_override import get_runtime_override
        ov = get_runtime_override()
        result = ov.apply_to(result)
    except Exception:
        pass

    return result


def list_builtin_providers() -> List[ProviderDef]:
    """column出所有内建 provider"""
    return list(_BUILTIN_PROVIDERS.values())


def list_provider_ids() -> List[str]:
    """column出所有内建 provider id"""
    return list(_BUILTIN_PROVIDERS.keys())


def resolve_provider_class(transport: str, provider_id: str = "") -> Optional[type]:
    """根据 transport and provider_id 选择对应's BaseLLMProvider 子class

    Args:
        transport: 传输协议（openai_chat | anthropic_messages）
        provider_id: provider id（optional，用于in llm_registry 中find已注册class）

    Returns:
        BaseLLMProvider 子class or None
    """
    from arh.llm.registry import llm_registry

    if transport == "anthropic_messages":
        # Anthropic 原生协议 → 使用 AnthropicProvider
        cls = llm_registry.get("anthropic")
        if cls is not None:
            return cls
        # 尝试dynamic导入
        try:
            from arh.llm.providers.anthropic_provider import AnthropicProvider
            return AnthropicProvider
        except ImportError:
            pass

    # openai_chat（默认）：先尝试in registry 中按 provider_id find，
    # 再回退to OpenAI 兼容 provider
    if provider_id:
        cls = llm_registry.get(provider_id)
        if cls is not None:
            return cls

    # 回退to OpenAI provider
    cls = llm_registry.get("openai")
    if cls is not None:
        return cls

    try:
        from arh.llm.providers.openai_provider import OpenAIProvider
        return OpenAIProvider
    except ImportError:
        pass

    return None


def get_user_model_aliases() -> Dict[str, Tuple[str, str, str]]:
    """from config.yaml 's model_aliases: 段read用户定义's模型别名

    Returns:
        {alias: (provider, model, base_url)} dict
        base_url 可能为Nonestring
    """
    result: Dict[str, Tuple[str, str, str]] = {}
    try:
        from arh.core.config import get_config
        config = get_config()
        aliases = config.model_aliases or {}
        for alias, entry in aliases.items():
            if isinstance(entry, dict):
                provider = entry.get("provider", "")
                model = entry.get("model", "")
                base_url = entry.get("base_url", "")
                if provider and model:
                    result[alias.strip().lower()] = (provider, model, base_url)
    except Exception:
        pass
    return result


__all__ = [
    "ProviderOverlay",
    "ProviderDef",
    "PROVIDER_ALIASES",
    "MODEL_ALIASES",
    "_BUILTIN_PROVIDERS",
    "normalize_provider",
    "get_builtin_provider",
    "resolve_user_provider",
    "resolve_provider_full",
    "resolve_api_key",
    "resolve_base_url",
    "normalize_model_for_provider",
    "build_provider_config",
    "list_builtin_providers",
    "list_provider_ids",
    "resolve_provider_class",
    "get_user_model_aliases",
]
