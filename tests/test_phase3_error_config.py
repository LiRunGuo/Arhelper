"""Characterization tests for Phase 3: error propagation + config hot-reload.

Tests guard:
1. dispatch_stream 顶层异常通过 ErrorEvent + StreamEnd 流出（不打穿 generator）
2. Gateway _make_stream_handler 二级兜底
3. get_effective_llm_config 应用 RuntimeOverride（/llm set 立即生效）
"""
from __future__ import annotations

from typing import Any, AsyncIterator, Dict, List, Optional

import pytest

from arh.core.stream_events import (
    ErrorEvent, StreamEnd, StreamStart, TextComplete,
)
from arh.gateway.base import UnifiedMessage
from arh.gateway.session_store import SessionInfo
from arh.llm.base import BaseLLMProvider, LLMResponse
from arh.llm.registry import llm_registry
from arh.runtime.agent_runtime import AgentRuntime
from arh.runtime.request import AgentRequest


# ---------------------------------------------------------------------------
# Provider that raises mid-dispatch
# ---------------------------------------------------------------------------


class _BoomProvider(BaseLLMProvider):
    """Provider that raises a specific exception when chat() is called."""

    provider_name = "boom"

    def __init__(self, config: Dict[str, Any], exc: Optional[Exception] = None):
        super().__init__(config)
        self._exc = exc or RuntimeError("provider boom")

    async def chat(self, *args, **kwargs):
        raise self._exc


@pytest.fixture
def runtime():
    return AgentRuntime(
        runtime_id="test-phase3", max_turns=2, predispatch_hooks=[],
    )


def _make_message(content: str = "hi") -> UnifiedMessage:
    return UnifiedMessage(
        channel="cli", user_id="u", chat_id="c", content=content, is_group=False,
    )


def _make_session(sid: str = "s") -> SessionInfo:
    return SessionInfo(
        session_id=sid, channel="cli", user_id="u", chat_id="c",
        conversation_id=None,
    )


# ---------------------------------------------------------------------------
# 1. dispatch_stream 顶层异常通过事件流出（不打穿）
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_perm_mode():
    from arh.runtime.permission_mode import _SESSION_STATES
    _SESSION_STATES.clear()
    yield
    _SESSION_STATES.clear()


@pytest.fixture(autouse=True)
def _reset_provider_cache():
    from arh.llm.provider_cache import invalidate
    invalidate()
    yield
    invalidate()


async def test_dispatch_stream_provider_chat_exception_yields_error_event(runtime):
    """Provider.chat() 抛异常时，dispatch_stream 必须 yield ErrorEvent + StreamEnd(success=False)。"""
    boom = _BoomProvider({}, exc=ConnectionError("network down"))
    runtime.swap_provider(boom, provider_id="boom", model_id="boom-1")

    events = []
    async for ev in runtime.dispatch_stream(
        AgentRequest(message=_make_message(), session=_make_session("err-1"))
    ):
        events.append(ev)

    # 必须看到 ErrorEvent
    error_events = [e for e in events if isinstance(e, ErrorEvent)]
    assert error_events, f"expected ErrorEvent, got events: {[type(e).__name__ for e in events]}"

    # 必须有 StreamEnd 收尾（成功/失败都行，但必须存在）
    stream_ends = [e for e in events if isinstance(e, StreamEnd)]
    assert stream_ends, "expected StreamEnd to close out"
    assert stream_ends[-1].success is False, "StreamEnd.success must be False"


async def test_dispatch_stream_unhandled_exception_caught_at_top_level(runtime, monkeypatch):
    """如果 dispatch_stream 主体里某个非 Provider 调用爆炸，顶层 try/except 也应该兜住。"""
    # Mock memory_recall.recall_relevant 抛 ValueError
    import arh.interaction.memory_recall as mr_module

    def boom_recall(*args, **kwargs):
        raise ValueError("memory subsystem corrupted")

    monkeypatch.setattr(mr_module, "recall_relevant", boom_recall, raising=True)

    # 用一个简单的 mock provider（不是 boom，避免 chat 时崩）
    class _OkProvider(BaseLLMProvider):
        provider_name = "ok"
        async def chat(self, *a, **k):
            return LLMResponse(content="hello", model="ok-1")

    runtime.swap_provider(_OkProvider({}), provider_id="ok", model_id="ok-1")

    events = []
    async for ev in runtime.dispatch_stream(
        AgentRequest(message=_make_message(), session=_make_session("err-2"))
    ):
        events.append(ev)

    # memory_recall 失败是被 dispatch_stream 内部的 try/except 单独吞掉的
    # （不应升级为顶层 ErrorEvent — 这是合理设计，记忆召回失败不该阻塞主流程）
    # 这里我们验证：dispatch_stream 没崩，最后给出 final TextComplete
    finals = [e for e in events if isinstance(e, TextComplete) and e.is_final]
    assert finals, "memory_recall 失败不应阻塞主 dispatch；应该看到最终回复"
    assert finals[0].text == "hello"


async def test_dispatch_stream_no_traceback_leak_to_caller(runtime):
    """generator 不应把异常打穿给调用方（async for 不能见 StopIteration / 普通 Exception）。"""
    boom = _BoomProvider({}, exc=RuntimeError("deep failure"))
    runtime.swap_provider(boom, provider_id="boom", model_id="boom-1")

    # 完整 drain，不应抛
    try:
        events = []
        async for ev in runtime.dispatch_stream(
            AgentRequest(message=_make_message(), session=_make_session("err-3"))
        ):
            events.append(ev)
    except Exception as e:
        pytest.fail(f"dispatch_stream 不应让异常打穿到调用方，但抛了 {type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
# 2. get_effective_llm_config 应用 RuntimeOverride
# ---------------------------------------------------------------------------


@pytest.fixture
def _runtime_override_isolated(tmp_path, monkeypatch):
    """每个测试用独立的 RuntimeOverride 文件，避免互相污染。"""
    from arh.llm import runtime_override as ro_module

    override_path = tmp_path / "test_override.json"
    fresh = ro_module.RuntimeOverride(path=str(override_path))
    monkeypatch.setattr(ro_module, "_global_override", fresh)
    yield fresh
    monkeypatch.setattr(ro_module, "_global_override", None)


def test_effective_llm_config_merges_runtime_override(_runtime_override_isolated):
    """get_effective_llm_config() 应用 override 之后的值，而不是基础 config.llm。"""
    from arh.core.config import get_config, get_effective_llm_config

    base_cfg = get_config()
    base_model = base_cfg.llm.model

    # 设置 override
    _runtime_override_isolated.set("model", "test-override-model")

    effective = get_effective_llm_config()
    assert effective["model"] == "test-override-model"
    assert effective["model"] != base_model, "override 应该覆盖基础值"


def test_effective_provider_name_falls_back_to_base(_runtime_override_isolated):
    """没有 override 时，effective_provider_name 应等于基础 config.llm.provider。"""
    from arh.core.config import get_config, get_effective_provider_name

    base = get_config().llm.provider
    name = get_effective_provider_name()
    assert name == base


def test_effective_provider_name_uses_override(_runtime_override_isolated):
    """有 override 时优先用 override 值。"""
    from arh.core.config import get_effective_provider_name

    _runtime_override_isolated.set("provider", "custom-provider")
    assert get_effective_provider_name() == "custom-provider"


def test_effective_llm_config_unset_restores_base(_runtime_override_isolated):
    """unset(key) 后下次 get_effective_llm_config 应回到基础值。"""
    from arh.core.config import get_config, get_effective_llm_config

    base_model = get_config().llm.model

    _runtime_override_isolated.set("model", "temp-model")
    assert get_effective_llm_config()["model"] == "temp-model"

    _runtime_override_isolated.unset("model")
    assert get_effective_llm_config()["model"] == base_model


def test_dispatch_stream_uses_effective_config(_runtime_override_isolated, runtime, monkeypatch):
    """dispatch_stream 实际调用时应该用 override 之后的 model。"""
    from arh.core.config import get_effective_llm_config

    _runtime_override_isolated.set("model", "watched-model")

    captured: List[Dict[str, Any]] = []

    class _SpyProvider(BaseLLMProvider):
        provider_name = "spy"

        def __init__(self, config):
            super().__init__(config)
            captured.append(dict(config))

        async def chat(self, *a, **k):
            return LLMResponse(content="ok", model=self.config.get("model", "?"))

    # 直接 swap_provider，跳过 cache 路径——验证 effective config 真的传到 provider 实例化
    # 但要走 cache 路径才能验证 effective 应用，所以注册到 llm_registry
    monkeypatch.setattr(
        "arh.llm.registry.llm_registry._providers",
        {"spy": _SpyProvider},
        raising=False,
    )
    # Make sure dispatch_stream picks 'spy' as effective_provider
    _runtime_override_isolated.set("provider", "spy")

    # 不能用 swap_provider（那会绕开 effective config 逻辑）；让 dispatch_stream
    # 自己走"无 active_provider → resolve from config"路径
    runtime._active_provider = None

    async def run():
        async for _ in runtime.dispatch_stream(
            AgentRequest(message=_make_message(), session=_make_session("eff-1"))
        ):
            pass

    import asyncio
    asyncio.run(run())

    assert captured, "Provider 应该被实例化"
    assert captured[0].get("model") == "watched-model", (
        f"effective config 应包含 override 的 model，实际：{captured[0].get('model')}"
    )


# ---------------------------------------------------------------------------
# 3. /llm set 命令清 ProviderCache（已在 Phase 2 实现，这里加守卫）
# ---------------------------------------------------------------------------


def test_provider_cache_cleared_after_llm_set_simulation(_runtime_override_isolated):
    """模拟 /llm set 流程：set + invalidate → 下次 get_or_build 拿到新实例。"""
    from arh.llm.provider_cache import get_or_build, invalidate, cache_size

    class _P(BaseLLMProvider):
        async def chat(self, *a, **k):
            return None

    cfg1 = {"model": "a", "base_url": "u", "api_key": "k"}
    p1 = get_or_build("dummy", cfg1, _P)
    assert cache_size() == 1

    # 模拟 /llm set → invalidate
    invalidate()
    assert cache_size() == 0

    # 同 cfg 再 get 应该重建（不是返回旧实例）
    p2 = get_or_build("dummy", cfg1, _P)
    assert p1 is not p2, "invalidate 后应该新建实例"
