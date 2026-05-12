"""
配置管理模块

参考 AstrBot 的 pydantic 配置校验 + 自动完整性检查，
以及 OpenClaw 的环境变量替换 + 多级回退设计，
实现灵活的多层配置加载。

增强特性：
- ${ENV_VAR} 环境变量替换（参考 OpenClaw）
- 配置完整性自动检查（参考 AstrBot，缺失项补全）
- LLM 故障转移配置
- 平台级安全策略配置
"""

import os
import re
from typing import Any, Dict, List, Optional

import yaml
from pydantic import BaseModel, Field
from dotenv import load_dotenv

load_dotenv()


# ---- 环境变量替换（参考 OpenClaw 的 env-substitution.ts） ----

def substitute_env_vars(value: Any) -> Any:
    """递归替换配置值中的 ${VAR_NAME} 环境变量引用

    支持：
    - ${VAR_NAME} → 替换为环境变量值
    - $${VAR} → 转义为字面 ${VAR}
    - 缺失变量保持原样（不报错，避免阻塞启动）
    """
    if isinstance(value, str):
        # 转义 $${...} → 临时标记
        result = value.replace("$${", "%%ESCAPED_DOLLAR%%")

        # 替换 ${VAR_NAME}
        def replace_var(match):
            var_name = match.group(1)
            env_val = os.getenv(var_name)
            if env_val is not None:
                return env_val
            # 缺失变量保持原样
            return match.group(0)

        result = re.sub(r"\$\{([A-Z_][A-Z0-9_]*)\}", replace_var, result)

        # 恢复转义
        result = result.replace("%%ESCAPED_DOLLAR%%", "${")
        return result

    elif isinstance(value, dict):
        return {k: substitute_env_vars(v) for k, v in value.items()}
    elif isinstance(value, list):
        return [substitute_env_vars(item) for item in value]
    return value


# ---- .env 加载（KEY=VALUE 简单格式，参考 python-dotenv 但更轻量） ----

def _load_env_file(env_path) -> None:
    """从 .env 文件加载 KEY=VALUE 到 os.environ（不覆盖已设置的）

    支持格式：
        KEY=value
        KEY="quoted value"
        KEY='single quoted'
        # 注释行跳过
        空行跳过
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
                # 去引号
                if (v.startswith('"') and v.endswith('"')) or \
                   (v.startswith("'") and v.endswith("'")):
                    v = v[1:-1]
                # 不覆盖已在 os.environ 里的（命令行/shell 优先级高）
                _os.environ.setdefault(k, v)
    except Exception:
        pass


# ---- 配置完整性检查（参考 AstrBot 的 check_config_integrity） ----

def check_config_integrity(default: dict, current: dict, path: str = "") -> dict:
    """递归检查配置完整性，缺失项自动补全，多余项保留

    Args:
        default: 默认配置
        current: 当前配置
        path: 当前路径（用于日志）

    Returns:
        补全后的配置
    """
    result = dict(current)
    changed = False

    for key, default_value in default.items():
        if key not in result:
            # 缺失项补全
            result[key] = default_value
            logger = __import__("logging").getLogger("arh.config")
            logger.debug(f"配置补全: {path}.{key}")
            changed = True
        elif isinstance(default_value, dict) and isinstance(result.get(key), dict):
            # 递归检查子配置
            patched = check_config_integrity(default_value, result[key], f"{path}.{key}")
            if patched != result[key]:
                result[key] = patched
                changed = True

    return result


# ---- 配置模型 ----

class LLMFallbackConfig(BaseModel):
    """LLM 故障转移配置（参考 OpenClaw 的 model-fallback.ts）"""
    enabled: bool = Field(default=False, description="是否启用故障转移")
    fallback_models: List[str] = Field(
        default=[],
        description="故障转移模型列表（如 ['openai/gpt-4', 'qwen/qwen-plus']）",
    )
    cooldown_seconds: int = Field(default=300, description="认证失败冷却时间（秒）")


class LLMSecurityConfig(BaseModel):
    """LLM 安全配置"""
    max_context_tokens: int = Field(default=128000, description="最大上下文 token 数")
    auto_compact_threshold: int = Field(default=100000, description="自动压缩阈值（token 数）")
    compress_threshold_ratio: float = Field(default=0.8, description="上下文占比超此值时触发压缩")
    protect_last_n: int = Field(default=4, description="压缩时保留最近 N 轮对话")
    max_output_tokens: int = Field(default=4096, description="最大输出 token 数")


class LLMProviderConfig(BaseModel):
    """LLM 提供商配置"""
    provider: str = Field(default="openai", description="LLM 提供商（openai/anthropic/qwen/deepseek/ollama）")
    api_key: str = Field(default="", description="API 密钥")
    base_url: Optional[str] = Field(default=None, description="自定义 API 地址")
    model: str = Field(default="gpt-3.5-turbo", description="默认模型名称")
    temperature: float = Field(default=0.7, ge=0.0, le=2.0, description="生成温度")
    max_tokens: int = Field(default=2048, ge=1, description="最大生成 token 数")
    # 流式 + 超时（参考 OpenHarness，避免长响应被硬 deadline 杀死）
    stream: bool = Field(default=True, description="启用 stream=True")
    first_chunk_timeout: float = Field(default=60.0, description="首 chunk 超时秒数")
    idle_timeout: float = Field(default=45.0, description="相邻 chunk 间最大空闲秒数")
    hard_deadline: float = Field(default=600.0, description="整个请求的硬上限秒数")
    connect_timeout: float = Field(default=15.0, description="httpx 连接超时秒数")
    fallback: LLMFallbackConfig = Field(default_factory=LLMFallbackConfig)
    security: LLMSecurityConfig = Field(default_factory=LLMSecurityConfig)


class CrawlerConfig(BaseModel):
    """爬虫模块配置"""
    enabled_platforms: List[str] = Field(
        default=["arxiv", "huggingface", "github", "openreview"],
        description="启用的爬取平台",
    )
    arxiv_frequency: str = Field(default="daily", description="Arxiv 爬取频率")
    huggingface_frequency: str = Field(default="daily", description="HuggingFace 爬取频率")
    github_frequency: str = Field(default="hourly", description="Github Trending 爬取频率")
    openreview_frequency: str = Field(default="weekly", description="OpenReview 爬取频率")
    keywords: List[str] = Field(default=[], description="核心关键词过滤")
    incremental: bool = Field(default=True, description="是否增量爬取")
    data_retention_days: int = Field(default=365, ge=1, description="数据保留天数")

    # 学术 API 配置（Phase 0 新增）
    semantic_scholar_api_key: str = Field(default="", description="Semantic Scholar API key（可选，提高速率限制）")
    openalex_email: str = Field(default="", description="OpenAX polite pool email")
    unpaywall_email: str = Field(default="", description="Unpaywall API email（必需）")
    crossref_email: str = Field(default="", description="Crossref polite pool mailto")
    ccf_deadlines_repo: str = Field(default="ccfddl/ccf-deadlines", description="CCF 截止日期 GitHub 仓库")


class GatewaySecurityConfig(BaseModel):
    """网关安全配置（参考 OpenClaw 的 auth 设计）"""
    auth_mode: str = Field(default="none", description="认证模式（none/token/password）")
    token: str = Field(default="", description="认证 Token")
    password: str = Field(default="", description="认证密码")
    rate_limit: int = Field(default=30, description="每分钟最大请求数")
    bind_mode: str = Field(default="loopback", description="绑定模式（loopback/lan/auto）")


class GatewayConfig(BaseModel):
    """网关/接入层配置"""
    enabled_channels: List[str] = Field(
        default=["cli"],
        description="启用的消息通道（cli/telegram/feishu/wechat）",
    )
    host: str = Field(default="127.0.0.1", description="服务绑定地址")
    port: int = Field(default=8900, ge=1, le=65535, description="服务端口")
    security: GatewaySecurityConfig = Field(default_factory=GatewaySecurityConfig)


class TelegramChannelConfig(BaseModel):
    """Telegram 通道配置"""
    token: str = Field(default="", description="Telegram Bot Token")
    allowed_users: List[int] = Field(default=[], description="允许的用户 ID")
    group_require_mention: bool = Field(default=True, description="群组中是否需要 @提及")
    api_base_url: str = Field(default="https://api.telegram.org", description="API 基础 URL")


class FeishuChannelConfig(BaseModel):
    """飞书通道配置"""
    app_id: str = Field(default="", description="飞书应用 ID")
    app_secret: str = Field(default="", description="飞书应用密钥")
    verification_token: str = Field(default="", description="事件订阅验证令牌")
    group_require_mention: bool = Field(default=False, description="群组中是否需要 @提及")


class WechatChannelConfig(BaseModel):
    """微信通道配置"""
    app_id: str = Field(default="", description="微信公众号 AppID")
    app_secret: str = Field(default="", description="微信公众号 AppSecret")
    token: str = Field(default="", description="消息校验 Token")
    webhook_mode: bool = Field(default=False, description="是否使用 Webhook 模式")


class DatabaseConfig(BaseModel):
    """数据库配置"""
    engine: str = Field(default="sqlite", description="数据库引擎（sqlite/mysql/postgresql）")
    sqlite_path: str = Field(default="data/arh.db", description="SQLite 数据库路径")
    url: Optional[str] = Field(default=None, description="数据库连接 URL（mysql/postgresql）")
    wal_mode: bool = Field(default=True, description="是否启用 SQLite WAL 模式")


class RedisConfig(BaseModel):
    """Redis 缓存配置"""
    enabled: bool = Field(default=False, description="是否启用 Redis")
    url: str = Field(default="redis://localhost:6379/0", description="Redis 连接地址")


class PluginConfig(BaseModel):
    """插件配置"""
    enabled: List[str] = Field(default=["help", "daily_push"], description="启用的插件列表")
    disabled: List[str] = Field(default=[], description="禁用的插件列表")
    extra_dirs: List[str] = Field(default=[], description="额外插件目录")


class MemoryConfig(BaseModel):
    """记忆系统配置"""
    dir: str = Field(default="data/memory", description="记忆存储目录")
    max_index_lines: int = Field(default=200, description="索引最大行数")
    auto_extract: bool = Field(default=True, description="是否自动提取记忆")
    extract_interval_turns: int = Field(default=10, description="每 N 轮对话提取一次记忆")


class UserProviderConfig(BaseModel):
    """用户自定义 provider 配置（config.yaml providers: 段）"""
    api_key: str = Field(default="", description="API 密钥（支持 ${ENV_VAR} 替换）")
    base_url: str = Field(default="", description="API 地址")
    transport: str = Field(default="openai_chat", description="传输协议：openai_chat | anthropic_messages")
    name: str = Field(default="", description="显示名称（可选）")
    key_env: str = Field(default="", description="API Key 对应的环境变量名（可选）")


class ModelAliasConfig(BaseModel):
    """模型别名配置（config.yaml model_aliases: 段）"""
    provider: str = Field(description="Provider id")
    model: str = Field(description="模型名称")
    base_url: str = Field(default="", description="自定义 API 地址（可选，覆盖 provider 默认值）")
    api_key: str = Field(default="", description="API 密钥（可选，覆盖 provider 默认值）")


class InteractionConfig(BaseModel):
    """交互系统配置"""
    wake_prefix: List[str] = Field(default=["/"], description="唤醒前缀列表")
    friend_auto_wake: bool = Field(default=True, description="私聊是否自动唤醒")
    ignore_at_all: bool = Field(default=False, description="是否忽略@全体")
    reply_prefix: str = Field(default="", description="回复前缀")
    reply_with_mention: bool = Field(default=False, description="回复时@提及发送者")
    reply_with_quote: bool = Field(default=False, description="回复时引用原消息")
    segmented_reply_enabled: bool = Field(default=False, description="是否启用分段回复（科研场景默认关闭）")
    segmented_reply_words_threshold: int = Field(default=150, description="分段回复字数阈值")
    segmented_reply_interval: List[float] = Field(default=[1.5, 3.5], description="分段回复间隔范围（秒）")


class ARHConfig(BaseModel):
    """ARH 核心配置"""
    app_name: str = Field(default="ARH", description="应用名称")
    debug: bool = Field(default=False, description="调试模式")
    command_prefix: str = Field(default="/", description="指令前缀")
    language: str = Field(default="zh-CN", description="语言设置")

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
    providers: Dict[str, Any] = Field(default_factory=dict, description="自定义 provider 配置")
    model_aliases: Dict[str, Any] = Field(default_factory=dict, description="模型别名")

    @classmethod
    def from_yaml(cls, config_path: str = "config.yaml") -> "ARHConfig":
        """从 YAML 配置文件加载配置"""
        # 优先从 ARH_HOME 自动选 config.yaml
        if config_path == "config.yaml":
            try:
                from arh.core.paths import get_config_path
                resolved = get_config_path()
                if resolved.exists():
                    config_path = str(resolved)
            except Exception:
                pass

        # 自动加载 ~/.arh/.env（用 python-dotenv，不强制依赖）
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

            # 1. 环境变量替换（参考 OpenClaw）
            config_data = substitute_env_vars(config_data)

            # 2. 配置完整性检查（参考 AstrBot）
            default_data = cls().model_dump()
            config_data = check_config_integrity(default_data, config_data)

            return cls(**config_data)
        return cls()

    @classmethod
    def load(cls, config_path: str = "config.yaml") -> "ARHConfig":
        """加载配置（环境变量 > 配置文件 > 默认值）"""
        config = cls.from_yaml(config_path)

        # 直接环境变量覆盖（最高优先级）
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
                # 类型转换
                if isinstance(current, int):
                    env_val = int(env_val)
                elif isinstance(current, float):
                    env_val = float(env_val)
                elif isinstance(current, bool):
                    env_val = env_val.lower() in ("true", "1", "yes")
                setattr(obj, attr_name, env_val)

        # 特殊处理
        if os.getenv("ARH_DEBUG"):
            config.debug = os.getenv("ARH_DEBUG").lower() in ("true", "1", "yes")

        return config


# 全局配置实例（延迟初始化）
_config: Optional[ARHConfig] = None


def get_config(config_path: str = "config.yaml") -> ARHConfig:
    """获取全局配置实例"""
    global _config
    if _config is None:
        _config = ARHConfig.load(config_path)
    return _config


def get_effective_llm_config() -> Dict[str, Any]:
    """获取应用了 RuntimeOverride 的 LLM 配置 dict。

    `config.llm.model_dump()` 是基础配置，但用户通过 `/llm set` 命令做的临时
    覆盖（持久化到 data/llm_state/runtime.json）必须先合并进来，否则
    "用户改了 model 但下次 dispatch 仍用旧 model" 这种 bug 会出现。

    所有 dispatch_stream / resume / Provider 实例化路径都必须用这个函数，
    而不是直接 `config.llm.model_dump()`。
    """
    cfg = get_config()
    base = cfg.llm.model_dump()
    try:
        from arh.llm.runtime_override import get_runtime_override
        return get_runtime_override().apply_to(base)
    except Exception:
        # 没装 runtime_override 模块（极端场景）/ 应用失败：用基础配置兜底
        return base


def get_effective_provider_name() -> str:
    """获取当前应当使用的 LLM provider 名（应用 RuntimeOverride 后）。"""
    cfg = get_config()
    base_provider = cfg.llm.provider
    try:
        from arh.llm.runtime_override import get_runtime_override
        ov = get_runtime_override()
        return ov.get("provider", base_provider) or base_provider
    except Exception:
        return base_provider


def reset_config():
    """重置配置实例（用于测试）"""
    global _config
    _config = None
