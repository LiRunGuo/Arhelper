"""
FallbackProvider — LLM 故障转移提供商

参考 OpenClaw 's model-fallback.ts and Claude Code 's provider 降级策略，
实现主提供商failed时自动切换to备用提供商。

核心设计：
- 冷却机制：认证failed后对提供商进row冷却，避免duplicaterequest
- 探测resume：冷却期ed后自动尝试resume主提供商
- error分class：区分可retryerror（timeout/限流）andnot可retryerror（认证/parameter）
- 透明代理：实现 BaseLLMProvider interface，对call方完全透明
"""

import time
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger
from arh.llm.base import BaseLLMProvider, LLMResponse

logger = get_logger(__name__)


class ProviderHealth:
    """提供商健康status跟踪"""

    def __init__(self, name: str, cooldown_seconds: int = 300):
        self.name = name
        self.cooldown_seconds = cooldown_seconds
        self.fail_count = 0
        self.last_fail_time: float = 0
        self.last_error: str = ""

    def record_failure(self, error: str) -> None:
        """记录failed"""
        self.fail_count += 1
        self.last_fail_time = time.time()
        self.last_error = error
        logger.warning(f"提供商 {self.name} failed (第{self.fail_count}次): {error}")

    def record_success(self) -> None:
        """记录success"""
        self.fail_count = 0
        self.last_error = ""

    def is_cooled_down(self) -> bool:
        """isnot处于冷却期"""
        if self.last_fail_time == 0:
            return False
        elapsed = time.time() - self.last_fail_time
        return elapsed < self.cooldown_seconds

    def should_probe(self) -> bool:
        """isnot应该探测（冷却期end，尝试resume）"""
        if self.last_fail_time == 0:
            return False
        elapsed = time.time() - self.last_fail_time
        return elapsed >= self.cooldown_seconds


class FallbackProvider(BaseLLMProvider):
    """故障转移 LLM 提供商

    包装主提供商，infailed时自动切换toconfig's备用提供商。

    使用方式：
        primary = OpenAIProvider(config)
        fallback = FallbackProvider(primary, fallback_config)
        result = await fallback.chat(messages)  # 自动故障转移
    """

    provider_name = "fallback"

    def __init__(
        self,
        primary: BaseLLMProvider,
        fallback_models: Optional[List[str]] = None,
        cooldown_seconds: int = 300,
    ):
        """
        Args:
            primary: 主提供商instance
            fallback_models: 备用模型columntable，format ['provider/model', ...]
            cooldown_seconds: 认证failed冷却time（秒）
        """
        super().__init__(primary.config)
        self.primary = primary
        self.fallback_models = fallback_models or []
        self.cooldown_seconds = cooldown_seconds

        # 健康status跟踪
        self._health: Dict[str, ProviderHealth] = {}
        self._register_health(primary.provider_name)
        for fm in self.fallback_models:
            provider_name = fm.split("/")[0] if "/" in fm else fm
            self._register_health(provider_name)

        # cache's备用提供商instance
        self._fallback_providers: Dict[str, BaseLLMProvider] = {}

    def _register_health(self, name: str) -> None:
        if name not in self._health:
            self._health[name] = ProviderHealth(name, self.cooldown_seconds)

    def _get_fallback_provider(self, model_spec: str) -> Optional[BaseLLMProvider]:
        """getorcreate备用提供商instance"""
        if model_spec in self._fallback_providers:
            return self._fallback_providers[model_spec]

        parts = model_spec.split("/", 1)
        provider_name = parts[0]
        model_name = parts[1] if len(parts) > 1 else ""

        from arh.llm.registry import llm_registry
        provider_cls = llm_registry.get(provider_name)
        if not provider_cls:
            logger.warning(f"备用提供商未注册: {provider_name}")
            return None

        # 构建config：继承主提供商's通用config，替换提供商and模型
        config = dict(self.primary.config)
        config["provider"] = provider_name
        if model_name:
            config["model"] = model_name

        try:
            provider = provider_cls(config)
            self._fallback_providers[model_spec] = provider
            return provider
        except Exception as e:
            logger.error(f"create备用提供商failed {model_spec}: {e}")
            return None

    @staticmethod
    def _is_auth_error(error: Exception) -> bool:
        """isnot为认证error（not可retry，需冷却）"""
        error_str = str(error).lower()
        return any(kw in error_str for kw in ("401", "403", "authentication", "unauthorized", "invalid api key", "permission"))

    @staticmethod
    def _is_retryable_error(error: Exception) -> bool:
        """isnot为可retryerror（timeout/限流，not冷却）"""
        error_str = str(error).lower()
        return any(kw in error_str for kw in ("timeout", "timed out", "429", "503", "500", "502", "connection", "overloaded"))

    async def chat(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        """带故障转移's对话call

        策略：
        1. 优先使用主提供商（如notin冷却期）
        2. 主提供商failed且为认证error → 冷却，尝试备用
        3. 主提供商failed且为可retryerror → not冷却，直接尝试备用
        """
        # 1. 尝试主提供商
        primary_health = self._health[self.primary.provider_name]
        if not primary_health.is_cooled_down():
            try:
                result = await self.primary.chat(
                    messages=messages,
                    model=model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=tools,
                )
                primary_health.record_success()
                return result
            except PermissionError as e:
                primary_health.record_failure(str(e))
                logger.warning(f"主提供商认证failed，切换to备用: {e}")
            except Exception as e:
                if self._is_auth_error(e):
                    primary_health.record_failure(str(e))
                    logger.warning(f"主提供商认证failed，切换to备用: {e}")
                elif not self._is_retryable_error(e):
                    # 非可retry非认证error（如parametererror），直接raise
                    raise
                else:
                    # 可retryerror，尝试备用但not冷却主提供商
                    logger.warning(f"主提供商暂时failed: {e}，尝试备用提供商")
        elif primary_health.should_probe():
            # 冷却期end，探测resume
            try:
                result = await self.primary.chat(
                    messages=messages,
                    model=model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=tools,
                )
                primary_health.record_success()
                logger.info(f"主提供商 {self.primary.provider_name} resume正常")
                return result
            except Exception as e:
                primary_health.record_failure(str(e))
                logger.warning(f"主提供商探测failed，continue使用备用: {e}")

        # 2. 尝试备用提供商
        for model_spec in self.fallback_models:
            provider_name = model_spec.split("/")[0] if "/" in model_spec else model_spec
            health = self._health.get(provider_name)
            if health and health.is_cooled_down():
                continue

            provider = self._get_fallback_provider(model_spec)
            if not provider:
                continue

            try:
                result = await provider.chat(
                    messages=messages,
                    model=model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=tools,
                )
                if health:
                    health.record_success()
                logger.info(f"备用提供商 {model_spec} callsuccess")
                return result
            except PermissionError as e:
                if health:
                    health.record_failure(str(e))
                logger.warning(f"备用提供商 {model_spec} 认证failed: {e}")
            except Exception as e:
                if health and self._is_auth_error(e):
                    health.record_failure(str(e))
                    logger.warning(f"备用提供商 {model_spec} 认证failed: {e}")
                elif not self._is_retryable_error(e):
                    raise
                else:
                    logger.warning(f"备用提供商 {model_spec} 暂时failed: {e}")

        # 3. 所有提供商都failed
        raise RuntimeError(f"所有 LLM 提供商均not可用（主: {self.primary.provider_name}, 备用: {self.fallback_models}）")

    async def chat_stream(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> Any:
        """流式对话（回退to主提供商）"""
        async for chunk in self.primary.chat_stream(messages, model, temperature, max_tokens):
            yield chunk
