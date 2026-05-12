"""
Configuration management module

References AstrBot's pydantic config validation + auto integrity check,
and OpenClaw's environment variable substitution + multi-level fallback design,
implementing flexible multi-layer config loading.

Enhanced features:
- ${ENV_VAR} environment variable substitution (ref: OpenClaw)
- Config integrity auto-check (ref: AstrBot, auto-completes missing items)
- LLM failover configuration
- Platform-level security policy configuration
"""

import os
import re
from typing import Any, Dict, List, Optional

import yaml
from pydantic import BaseModel, Field
from dotenv import load_dotenv

load_dotenv()


# ---- Environment variable substitution (ref: OpenClaw's env-substitution.ts) ----

def substitute_env_vars(value: Any) -> Any:
    """Recursively replace ${VAR_NAME} environment variable references in config values

    Supports:
    - ${VAR_NAME} -> replaced with environment variable value
    - $${VAR} -> escaped as literal ${VAR}
    - Missing variables are kept as-is (no error, to avoid blocking startup)
    """
    if isinstance(value, str):
        # Escape $${...} -> temporary marker
        result = value.replace("$${", "%%ESCAPED_DOLLAR%%")

        # Replace ${VAR_NAME}
        def replace_var(match):
            var_name = match.group(1)
            env_val = os.getenv(var_name)
            if env_val is not None:
                return env_val
            # Missing variable stays as-is
            return match.group(0)

        result = re.sub(r"\$\{([A-Z_][A-Z0-9_]*)\}", replace_var, result)

        # Restore escaped
        result = result.replace("%%ESCAPED_DOLLAR%%", "${")
        return result

    elif isinstance(value, dict):
        return {k: substitute_env_vars(v) for k, v in value.items()}
    elif isinstance(value, list):
        return [substitute_env_vars(item) for item in value]
    return value


# ---- .env loading (KEY=VALUE simple format, lighter than python-dotenv) ----

def _load_env_file(env_path) -> None:
    """Load KEY=VALUE from .env file into os.environ (does not overwrite existing values)

    Supported formats:
        KEY=value
        KEY="quoted value"
        KEY='single quoted'
        # comment lines are skipped
        blank lines are skipped
    """
    import os as _os
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k = k.strip()
                v = v.strip()
                # Strip quotes
                if (v.startswith('"') and v.endswith('"')) or \
                   (v.startswith("'") and v.endswith("'")):
                    v = v[1:-1]
                # Do not overwrite values already in os.environ (CLI/shell has higher priority)
                _os.environ.setdefault(k, v)
    except Exception:
        pass


# ---- Config integrity check (ref: AstrBot's check_config_integrity) ----

def check_config_integrity(default: dict, current: dict, path: str = "") -> dict:
    """Recursively check config integrity, auto-complete missing items, preserve extras

    Args:
        default: Default config
        current: Current config
        path: Current path (for logging)

    Returns:
        Completed config
    """
    result = dict(current)
    changed = False

    for key, default_value in default.items():
        if key not in result:
            # Missing item, fill with default
            result[key] = default_value
            logger = __import__("logging").getLogger("arh.config")
            logger.debug(f"Config completed: {path}.{key}")
            changed = True
        elif isinstance(default_value, dict) and isinstance(result.get(key), dict):
            # Recursively check sub-config
            patched = check_config_integrity(default_value, result[key], f"{path}.{key}")
            if patched != result[key]:
                result[key] = patched
                changed = True

    return result


# ---- Config models ----

class LLMFallbackConfig(BaseModel):
    """LLM failover configuration (ref: OpenClaw's model-fallback.ts)"""
    enabled: bool = Field(default=False, description="Whether to enable failover")
    fallback_models: List[str] = Field(
        default=[],
        description="Failover model list (e.g. ['openai/gpt-4', 'qwen/qwen-plus'])",
    )
    cooldown_seconds: int = Field(default=300, description="Auth failure cooldown (seconds)")


class LLMSecurityConfig(BaseModel):
    """LLM security configuration"""
    max_context_tokens: int = Field(default=128000, description="Max context tokens")
    auto_compact_threshold: int = Field(default=100000, description="Auto-compact threshold (tokens)")
    compress_threshold_ratio: float = Field(default=0.8, description="Trigger compression when context ratio exceeds this")
    protect_last_n: int = Field(default=4, description="Keep last N turns when compressing")
    max_output_tokens: int = Field(default=4096, description="Max output tokens")


class LLMProviderConfig(BaseModel):
    """LLM provider configuration"""
    provider: str = Field(default="openai", description="LLM provider (openai/anthropic/qwen/deepseek/ollama)")
    api_key: str = Field(default="", description="API key")
    base_url: Optional[str] = Field(default=None, description="Custom API base URL")
    model: str = Field(default="gpt-3.5-turbo", description="Default model name")
    temperature: float = Field(default=0.7, ge=0.0, le=2.0, description="Generation temperature")
    max_tokens: int = Field(default=2048, ge=1, description="Max generated tokens")
    # Streaming + timeout (ref: OpenHarness, prevent long responses from being killed by hard deadline)
    stream: bool = Field(default=True, description="Enable stream=True")
    first_chunk_timeout: float = Field(default=60.0, description="First chunk timeout (seconds)")
    idle_timeout: float = Field(default=45.0, description="Max idle time between chunks (seconds)")
    hard_deadline: float = Field(default=600.0, description="Hard cap for the entire request (seconds)")
    connect_timeout: float = Field(default=15.0, description="httpx connect timeout (seconds)")
    fallback: LLMFallbackConfig = Field(default_factory=LLMFallbackConfig)
    security: LLMSecurityConfig = Field(default_factory=LLMSecurityConfig)


class CrawlerConfig(BaseModel):
    """Crawler module configuration"""
    enabled_platforms: List[str] = Field(
        default=["arxiv", "huggingface", "github", "openreview"],
        description="Enabled crawl platforms",
    )
    arxiv_frequency: str = Field(default="daily", description="Arxiv crawl frequency")
    huggingface_frequency: str = Field(default="daily", description="HuggingFace crawl frequency")
    github_frequency: str = Field(default="hourly", description="GitHub Trending crawl frequency")
    openreview_frequency: str = Field(default="weekly", description="OpenReview crawl frequency")
    keywords: List[str] = Field(default=[], description="Core keyword filters")
    incremental: bool = Field(default=True, description="Whether to crawl incrementally")
    data_retention_days: int = Field(default=365, ge=1, description="Data retention (days)")

    # Academic API config (Phase 0 new)
    semantic_scholar_api_key: str = Field(default="", description="Semantic Scholar API key (optional, increases rate limit)")
    openalex_email: str = Field(default="", description="OpenAlex polite pool email")
    unpaywall_email: str = Field(default="", description="Unpaywall API email (required)")
    crossref_email: str = Field(default="", description="Crossref polite pool mailto")
    ccf_deadlines_repo: str = Field(default="ccfddl/ccf-deadlines", description="CCF deadlines GitHub repo")


class GatewaySecurityConfig(BaseModel):
    """Gateway security configuration (ref: OpenClaw's auth design)"""
    auth_mode: str = Field(default="none", description="Auth mode (none/token/password)")
    token: str = Field(default="", description="Auth token")
    password: str = Field(default="", description="Auth password")
    rate_limit: int = Field(default=30, description="Max requests per minute")
    bind_mode: str = Field(default="loopback", description="Bind mode (loopback/lan/auto)")


class GatewayConfig(BaseModel):
    """Gateway/access layer configuration"""
    enabled_channels: List[str] = Field(
        default=["cli"],
        description="Enabled message channels (cli/telegram/feishu/wechat)",
    )
    host: str = Field(default="127.0.0.1", description="Service bind address")
    port: int = Field(default=8900, ge=1, le=65535, description="Service port")
    security: GatewaySecurityConfig = Field(default_factory=GatewaySecurityConfig)


class TelegramChannelConfig(BaseModel):
    """Telegram channel configuration"""
    token: str = Field(default="", description="Telegram Bot Token")
    allowed_users: List[int] = Field(default=[], description="Allowed user IDs")
    group_require_mention: bool = Field(default=True, description="Whether @mention is required in groups")
    api_base_url: str = Field(default="https://api.telegram.org", description="API base URL")


class FeishuChannelConfig(BaseModel):
    """Feishu channel configuration"""
    app_id: str = Field(default="", description="Feishu app ID")
    app_secret: str = Field(default="", description="Feishu app secret")
    verification_token: str = Field(default="", description="Event subscription verification token")
    group_require_mention: bool = Field(default=False, description="Whether @mention is required in groups")


class WechatChannelConfig(BaseModel):
    """WeChat channel configuration"""
    app_id: str = Field(default="", description="WeChat official account AppID")
    app_secret: str = Field(default="", description="WeChat official account AppSecret")
    token: str = Field(default="", description="Message verification token")
    webhook_mode: bool = Field(default=False, description="Whether to use Webhook mode")


class DatabaseConfig(BaseModel):
    """Database configuration"""
    engine: str = Field(default="sqlite", description="Database engine (sqlite/mysql/postgresql)")
    sqlite_path: str = Field(default="data/arh.db", description="SQLite database path")
    url: Optional[str] = Field(default=None, description="Database connection URL (mysql/postgresql)")
    wal_mode: bool = Field(default=True, description="Whether to enable SQLite WAL mode")


class RedisConfig(BaseModel):
    """Redis cache configuration"""
    enabled: bool = Field(default=False, description="Whether to enable Redis")
    url: str = Field(default="redis://localhost:6379", description="Redis connection URL")


class PluginConfig(BaseModel):
    """Plugin module configuration"""
    enabled: List[str] = Field(default=["help", "daily_push"], description="List of enabled plugins")
    disabled: List[str] = Field(default=[], description="List of disabled plugins")
    extra_dirs: List[str] = Field(default=[], description="Extra plugin directories")


class MemoryConfig(BaseModel):
    """Memory module configuration"""
    enabled: bool = Field(default=True, description="Whether to enable memory")
    short_term_limit: int = Field(default=50, description="Short-term memory limit")
    long_term_enabled: bool = Field(default=True, description="Whether to enable long-term memory")
    session_enabled: bool = Field(default=True, description="Whether to enable session memory")
    reflection_enabled: bool = Field(default=True, description="Whether to enable session reflection/summary")


class InteractionConfig(BaseModel):
    """Interaction response configuration"""
    reply_prefix: str = Field(default="", description="Reply prefix")
    reply_with_mention: bool = Field(default=False, description="Mention sender when replying")
    reply_with_quote: bool = Field(default=False, description="Quote original message when replying")
    segmented_reply_enabled: bool = Field(default=False, description="Enable segmented replies (disabled by default for research scenarios)")
    segmented_reply_words_threshold: int = Field(default=150, description="Segmented reply word threshold")
    segmented_reply_interval: List[float] = Field(default=[1.5, 3.5], description="Segmented reply interval range (seconds)")


class UIConfig(BaseModel):
    """UI theme configuration"""
    theme: str = Field(
        default="auto",
        description="UI theme: auto | dark | light | dark-daltonized | light-daltonized | dark-ansi | light-ansi"
    )


class ARHConfig(BaseModel):
    """ARH core configuration"""
    app_name: str = Field(default="ARH", description="Application name")
    debug: bool = Field(default=False, description="Debug mode")
    command_prefix: str = Field(default="/", description="Command prefix")
    language: str = Field(default="zh-CN", description="Language setting")

    llm: LLMProviderConfig = Field(default_factory=LLMProviderConfig)
    crawler: CrawlerConfig = Field(default_factory=CrawlerConfig)
    gateway: GatewayConfig = Field(default_factory=GatewayConfig)
    telegram: TelegramChannelConfig = Field(default_factory=TelegramChannelConfig)
    feishu: FeishuChannelConfig = Field(default_factory=FeishuChannelConfig)
    wechat: WechatChannelConfig = Field(default_factory=WechatChannelConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    redis: RedisConfig = Field(default_factory=RedisConfig)
    plugin: PluginConfig = Field(default_factory=PluginConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    interaction: InteractionConfig = Field(default_factory=InteractionConfig)
    ui: UIConfig = Field(default_factory=UIConfig, description="UI theme configuration")
    providers: Dict[str, Any] = Field(default_factory=dict, description="Custom provider config")
    model_aliases: Dict[str, Any] = Field(default_factory=dict, description="Model aliases")

    @classmethod
    def from_yaml(cls, config_path: str = "config.yaml") -> "ARHConfig":
        """Load configuration from YAML file"""
        # Prefer automatic selection from ARH_HOME
        if config_path == "config.yaml":
            try:
                from arh.core.paths import get_config_path
                resolved = get_config_path()
                if resolved.exists():
                    config_path = str(resolved)
            except Exception:
                pass

        # Auto-load ~/.arh/.env (using python-dotenv, not a hard dependency)
        try:
            from arh.core.paths import get_env_path
            env_file = get_env_path()
            if env_file.exists():
                _load_env_file(env_file)
        except Exception:
            pass

        if os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as f:
                config_data = yaml.safe_load(f) or {}

            # 1. Environment variable substitution (ref: OpenClaw)
            config_data = substitute_env_vars(config_data)

            # 2. Config integrity check (ref: AstrBot)
            default_data = cls().model_dump()
            config_data = check_config_integrity(default_data, config_data)

            return cls(**config_data)
        return cls()

    @classmethod
    def load(cls, config_path: str = "config.yaml") -> "ARHConfig":
        """Load configuration (env vars > config file > defaults)"""
        config = cls.from_yaml(config_path)

        # Direct environment variable overrides (highest priority)
        env_overrides = {
            "ARH_LLM_API_KEY": ("llm", "api_key"),
            "ARH_LLM_BASE_URL": ("llm", "base_url"),
            "ARH_LLM_MODEL": ("llm", "model"),
            "ARH_GATEWAY_PORT": ("gateway", "port"),
            "ARH_GATEWAY_TOKEN": ("gateway", "security", "token"),
        }

        for env_var, config_path_tuple in env_overrides.items():
            env_val = os.getenv(env_var)
            if env_val is not None:
                obj = config
                for attr in config_path_tuple[:-1]:
                    obj = getattr(obj, attr)
                attr_name = config_path_tuple[-1]
                current = getattr(obj, attr_name)
                # Type conversion
                if isinstance(current, int):
                    env_val = int(env_val)
                elif isinstance(current, float):
                    env_val = float(env_val)
                elif isinstance(current, bool):
                    env_val = env_val.lower() in ("true", "1", "yes")
                setattr(obj, attr_name, env_val)

        # Special handling
        if os.getenv("ARH_DEBUG"):
            config.debug = os.getenv("ARH_DEBUG").lower() in ("true", "1", "yes")

        return config


# Global config instance (lazy initialization)
_config: Optional[ARHConfig] = None


def get_config(config_path: str = "config.yaml") -> ARHConfig:
    """Get the global config instance"""
    global _config
    if _config is None:
        _config = ARHConfig.load(config_path)
    return _config


def get_effective_llm_config() -> Dict[str, Any]:
    """Get LLM config dict with RuntimeOverride applied.

    `config.llm.model_dump()` is the base config, but temporary overrides
    made by the user via `/llm set` command (persisted to data/llm_state/runtime.json)
    must be merged first, otherwise bugs like "user changed model but next dispatch
    still uses old model" will occur.

    All dispatch_stream / resume / Provider instantiation paths must use this function,
    not `config.llm.model_dump()` directly.
    """
    cfg = get_config()
    base = cfg.llm.model_dump()
    try:
        from arh.llm.runtime_override import get_runtime_override
        return get_runtime_override().apply_to(base)
    except Exception:
        # No runtime_override module installed (edge case) / apply failed: use base config as fallback
        return base


def get_effective_provider_name() -> str:
    """Get the LLM provider name that should be used currently (after applying RuntimeOverride)."""
    cfg = get_config()
    base_provider = cfg.llm.provider
    try:
        from arh.llm.runtime_override import get_runtime_override
        ov = get_runtime_override()
        return ov.get("provider", base_provider) or base_provider
    except Exception:
        return base_provider


def reset_config():
    """Reset config instance (for testing)"""
    global _config
    _config = None
