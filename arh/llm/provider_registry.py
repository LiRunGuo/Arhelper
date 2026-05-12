"""
ProviderRegistry — 增强版 LLM Provider 注册table

基于 providers_def.py 's ProviderDef system重构，保持向后兼容：
- 用 _BUILTIN_PROVIDERS (ProviderDef) 替代旧's _DEFAULT_PROVIDERS (dict)
- resolve_provider() 使用 resolve_provider_full()
- resolve_api_key() 多源凭证parse
- build_provider_config() 构建完整 provider config
- 保留 ProviderInfo + 健康探测功能（向后兼容）

参考 OpenHarness api/provider.py 's ProviderInfo / detect：
- start时parallel对每个已config's provider 做健康check
- 提供 get_healthy() / is_healthy(name) 查询interface
- run时可 refresh 重新探测
"""

import asyncio
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


@dataclass
class ProviderInfo:
    """Provider 元info + 健康status

    向后兼容's数据结构，由 ProviderDef 驱动构建。
    """
    name: str
    default_model: str = ""
    default_base_url: str = ""
    env_key: str = ""
    api_key: str = ""                 # config 直接提供's key（优先级高于 env）
    has_api_key: bool = False
    health_status: str = "unknown"    # unknown / healthy / unreachable / auth_failed
    last_check_time: float = 0.0
    last_error: str = ""
    response_time_ms: Optional[int] = None
    # 新增：来自 ProviderDef 's transport info
    transport: str = "openai_chat"
    api_key_env_vars: tuple = ()      # 所有 env vars
    is_aggregator: bool = False

    def is_healthy(self) -> bool:
        return self.health_status == "healthy"

    def resolved_api_key(self) -> str:
        """get实际使用's api_key：config 优先，env 次之"""
        if self.api_key:
            return self.api_key
        # check所有 api_key_env_vars
        for env_var in self.api_key_env_vars:
            val = os.environ.get(env_var, "")
            if val:
                return val
        # 回退to旧's单 env_key
        if self.env_key:
            return os.environ.get(self.env_key, "")
        return ""

    def to_summary(self) -> str:
        rt = f", {self.response_time_ms}ms" if self.response_time_ms else ""
        status_icon = {
            "healthy": "ok",
            "unreachable": "X",
            "auth_failed": "AUTH_FAIL",
            "unknown": "?",
        }.get(self.health_status, "?")
        key_hint = "key" if self.has_api_key else "no-key"
        url_hint = f" @ {self.default_base_url}" if self.default_base_url else ""
        return f"[{status_icon}] {self.name} [{self.health_status}{rt}, {key_hint}]{url_hint}"


class ProviderRegistry:
    """global provider 探测/健康监控

    重构后基于 providers_def.ProviderDef 驱动，
    但保持 ProviderInfo + register() / get() / probe_all() 向后兼容。
    """

    def __init__(self):
        self._providers: Dict[str, ProviderInfo] = {}

    def register(self, name: str, info: Optional[Dict] = None) -> ProviderInfo:
        """注册一个 provider

        兼容旧interface（dict-based info）and新 ProviderDef system。
        优先from ProviderDef 构建元info，info dict 作为覆盖。
        """
        from arh.llm.providers_def import (
            resolve_provider_full,
            resolve_api_key,
            resolve_base_url,
        )

        # from ProviderDef get默认info
        pdef = resolve_provider_full(name)
        if pdef is not None:
            # 使用 ProviderDef 'sinfo作为基础
            api_key_from_config = ""
            if info and isinstance(info, dict):
                api_key_from_config = info.get("api_key", "")

            # 默认模型：from info or config 中推断
            default_model = ""
            if info and isinstance(info, dict):
                default_model = info.get("default_model", "")
            if not default_model:
                # from config 中read
                try:
                    from arh.core.config import get_config
                    config = get_config()
                    if name == config.llm.provider:
                        default_model = config.llm.model
                except Exception:
                    pass

            # base_url：ProviderDef + info 覆盖
            explicit_url = ""
            if info and isinstance(info, dict):
                explicit_url = info.get("default_base_url", "")
            resolved_base = resolve_base_url(pdef, explicit_url)

            # api_key：ProviderDef + info 覆盖
            resolved_key = resolve_api_key(pdef, api_key_from_config)

            # env_key：取第一个（向后兼容）
            env_key = pdef.api_key_env_vars[0] if pdef.api_key_env_vars else ""

            has_key = bool(resolved_key) or any(
                os.environ.get(ev) for ev in pdef.api_key_env_vars
            )

            pinfo = ProviderInfo(
                name=pdef.id,
                default_model=default_model,
                default_base_url=resolved_base,
                env_key=env_key,
                api_key=api_key_from_config,
                has_api_key=has_key,
                transport=pdef.transport,
                api_key_env_vars=pdef.api_key_env_vars,
                is_aggregator=pdef.is_aggregator,
            )
        else:
            # 未知 provider：用旧逻辑
            meta = dict(info or {})
            api_key_from_config = meta.get("api_key", "")
            env_key = meta.get("env_key", "")
            has_key = bool(api_key_from_config) or bool(
                env_key and os.environ.get(env_key)
            )
            pinfo = ProviderInfo(
                name=name,
                default_model=meta.get("default_model", ""),
                default_base_url=meta.get("default_base_url", ""),
                env_key=env_key,
                api_key=api_key_from_config,
                has_api_key=has_key,
                transport=meta.get("transport", "openai_chat"),
            )

        self._providers[name] = pinfo
        return pinfo

    def get(self, name: str) -> Optional[ProviderInfo]:
        return self._providers.get(name)

    def list_all(self) -> List[ProviderInfo]:
        return list(self._providers.values())

    def list_healthy(self) -> List[ProviderInfo]:
        return [p for p in self._providers.values() if p.is_healthy()]

    async def probe_all(self, timeout: float = 5.0) -> None:
        """parallel探测所有已注册 provider 's健康度"""
        tasks = [self._probe_one(p, timeout) for p in self._providers.values()]
        await asyncio.gather(*tasks, return_exceptions=True)
        # print摘要
        summaries = [p.to_summary() for p in self._providers.values()]
        logger.info(f"[Provider] 健康checkcomplete: {' | '.join(summaries)}")

    async def _probe_one(self, pinfo: ProviderInfo, timeout: float) -> None:
        """探测单个 provider"""
        if not pinfo.has_api_key and pinfo.name != "ollama":
            pinfo.health_status = "auth_failed"
            pinfo.last_error = f"未set {pinfo.env_key} 且 config.llm.api_key 为None"
            pinfo.last_check_time = time.time()
            return

        t0 = time.time()
        try:
            import httpx
            url = pinfo.default_base_url.rstrip("/")
            api_key = pinfo.resolved_api_key()

            # 基于 transport class型决定探测端点and headers
            if pinfo.transport == "anthropic_messages":
                # Anthropic 系column：用 /v1/models 端点
                if "/v1" in url:
                    probe_url = f"{url}/models"
                else:
                    probe_url = f"{url}/v1/models"
                headers = {
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                }
            elif pinfo.name == "ollama":
                probe_url = f"{url.replace('/v1', '')}/api/tags"
                headers = {}
            else:
                # OpenAI 兼容interface（openai_chat transport）
                if "/v1" in url:
                    probe_url = f"{url}/models"
                else:
                    probe_url = f"{url}/v1/models"
                if api_key:
                    headers = {"Authorization": f"Bearer {api_key}"}
                else:
                    headers = {}

            # 走代理（复用已有环境变量）
            proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
            kwargs = {"timeout": timeout, "http1": True, "http2": False}
            if proxy:
                kwargs["proxy"] = proxy

            async with httpx.AsyncClient(**kwargs) as client:
                r = await client.get(probe_url, headers=headers)
                if r.status_code == 200:
                    pinfo.health_status = "healthy"
                    pinfo.response_time_ms = int((time.time() - t0) * 1000)
                elif r.status_code in (401, 403):
                    pinfo.health_status = "auth_failed"
                    pinfo.last_error = f"HTTP {r.status_code}: {r.text[:200]}"
                else:
                    pinfo.health_status = "unreachable"
                    pinfo.last_error = f"HTTP {r.status_code}: {r.text[:200]}"
        except Exception as e:
            pinfo.health_status = "unreachable"
            pinfo.last_error = f"{type(e).__name__}: {str(e)[:150]}"
        finally:
            pinfo.last_check_time = time.time()


# ---- 便捷function（供外部直接call） ----

def resolve_provider(provider_id: str) -> Optional[ProviderInfo]:
    """fromglobal registry 中find provider（便捷入口）

    若尚未注册，自动from ProviderDef system注册。
    """
    from arh.llm.providers_def import resolve_provider_full, normalize_provider

    canonical = normalize_provider(provider_id)
    pinfo = provider_registry.get(canonical)
    if pinfo is not None:
        return pinfo

    # 自动注册
    pdef = resolve_provider_full(canonical)
    if pdef is not None:
        return provider_registry.register(pdef.id)

    return None


def resolve_api_key(provider_id: str, explicit_key: str = "") -> str:
    """多源凭证parse（便捷入口）

    Args:
        provider_id: provider id（support别名）
        explicit_key: 显式 api_key（优先级最高）

    Returns:
        parseto's api_key
    """
    from arh.llm.providers_def import resolve_provider_full, resolve_api_key as _resolve

    pdef = resolve_provider_full(provider_id)
    if pdef is None:
        return explicit_key
    return _resolve(pdef, explicit_key)


def build_provider_config(
    provider_id: str,
    model_id: str,
    api_key: str = "",
    base_url: str = "",
) -> Dict[str, Any]:
    """构建完整 provider config（便捷入口）

    Args:
        provider_id: provider id（support别名）
        model_id: 模型名
        api_key: 显式 api_key
        base_url: 显式 base_url

    Returns:
        可传给 provider class's config dict
    """
    from arh.llm.providers_def import build_provider_config as _build

    return _build(provider_id, model_id, api_key, base_url)


# globalinstance
provider_registry = ProviderRegistry()
