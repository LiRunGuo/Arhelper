"""
ProviderRegistry — 增强版 LLM Provider 注册表

参考 OpenHarness api/provider.py 的 ProviderInfo / detect：
- 启动时并行对每个已配置的 provider 做健康检查
- 提供 get_healthy() / is_healthy(name) 查询接口
- 运行时可 refresh 重新探测
"""

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


@dataclass
class ProviderInfo:
    """Provider 元信息 + 健康状态"""
    name: str
    default_model: str = ""
    default_base_url: str = ""
    env_key: str = ""
    api_key: str = ""                 # config 直接提供的 key（优先级高于 env）
    has_api_key: bool = False
    health_status: str = "unknown"    # unknown / healthy / unreachable / auth_failed
    last_check_time: float = 0.0
    last_error: str = ""
    response_time_ms: Optional[int] = None

    def is_healthy(self) -> bool:
        return self.health_status == "healthy"

    def resolved_api_key(self) -> str:
        """获取实际使用的 api_key：config 优先，env 次之"""
        if self.api_key:
            return self.api_key
        import os
        if self.env_key:
            return os.environ.get(self.env_key, "")
        return ""

    def to_summary(self) -> str:
        rt = f", {self.response_time_ms}ms" if self.response_time_ms else ""
        status_icon = {
            "healthy": "✓",
            "unreachable": "✗",
            "auth_failed": "🔑✗",
            "unknown": "?",
        }.get(self.health_status, "?")
        key_hint = "key" if self.has_api_key else "no-key"
        url_hint = f" @ {self.default_base_url}" if self.default_base_url else ""
        return f"{status_icon} {self.name} [{self.health_status}{rt}, {key_hint}]{url_hint}"


# 预定义 provider 元信息
_DEFAULT_PROVIDERS = {
    "openai": {
        "default_model": "gpt-3.5-turbo",
        "default_base_url": "https://api.openai.com/v1",
        "env_key": "OPENAI_API_KEY",
    },
    "anthropic": {
        "default_model": "claude-3-5-sonnet-20241022",
        "default_base_url": "https://api.anthropic.com",
        "env_key": "ANTHROPIC_API_KEY",
    },
    "ollama": {
        "default_model": "llama3",
        "default_base_url": "http://localhost:11434",
        "env_key": "",
    },
    "deepseek": {
        "default_model": "deepseek-chat",
        "default_base_url": "https://api.deepseek.com",
        "env_key": "DEEPSEEK_API_KEY",
    },
    "qwen": {
        "default_model": "qwen-plus",
        "default_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "env_key": "DASHSCOPE_API_KEY",
    },
}


class ProviderRegistry:
    """全局 provider 探测/健康监控"""

    def __init__(self):
        self._providers: Dict[str, ProviderInfo] = {}

    def register(self, name: str, info: Optional[Dict] = None) -> ProviderInfo:
        """注册一个 provider"""
        meta = dict(_DEFAULT_PROVIDERS.get(name, {}))
        if info:
            meta.update(info)
        import os
        api_key_from_config = meta.get("api_key", "") if info else ""
        env_key = meta.get("env_key", "")
        has_key = bool(api_key_from_config) or bool(env_key and os.environ.get(env_key))
        pinfo = ProviderInfo(
            name=name,
            default_model=meta.get("default_model", ""),
            default_base_url=meta.get("default_base_url", ""),
            env_key=env_key,
            api_key=api_key_from_config,
            has_api_key=has_key,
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
        """并行探测所有已注册 provider 的健康度"""
        tasks = [self._probe_one(p, timeout) for p in self._providers.values()]
        await asyncio.gather(*tasks, return_exceptions=True)
        # 打印摘要
        summaries = [p.to_summary() for p in self._providers.values()]
        logger.info(f"[Provider] 健康检查完成: {' | '.join(summaries)}")

    async def _probe_one(self, pinfo: ProviderInfo, timeout: float) -> None:
        """探测单个 provider"""
        if not pinfo.has_api_key and pinfo.name != "ollama":
            pinfo.health_status = "auth_failed"
            pinfo.last_error = f"未设置 {pinfo.env_key} 且 config.llm.api_key 为空"
            pinfo.last_check_time = time.time()
            return

        t0 = time.time()
        try:
            import httpx
            import os
            url = pinfo.default_base_url.rstrip("/")
            api_key = pinfo.resolved_api_key()

            # 各家的简单健康端点
            # 注意：OpenAI 兼容接口（OpenRouter/DeepSeek/千问等）都用 /models 端点
            if pinfo.name == "openai":
                # 如果 base_url 已经带 /v1，直接 /models；否则加 /v1/models
                if "/v1" in url:
                    probe_url = f"{url}/models"
                else:
                    probe_url = f"{url}/v1/models"
                headers = {"Authorization": f"Bearer {api_key}"}
            elif pinfo.name == "anthropic":
                probe_url = f"{url}/v1/models"
                headers = {
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                }
            elif pinfo.name == "ollama":
                probe_url = f"{url.replace('/v1', '')}/api/tags"
                headers = {}
            elif pinfo.name in ("deepseek", "qwen"):
                probe_url = f"{url}/models" if "/v1" in url else f"{url}/v1/models"
                headers = {"Authorization": f"Bearer {api_key}"}
            else:
                # 未知 provider：跳过探测
                pinfo.health_status = "unknown"
                pinfo.last_check_time = time.time()
                return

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


# 全局实例
provider_registry = ProviderRegistry()
