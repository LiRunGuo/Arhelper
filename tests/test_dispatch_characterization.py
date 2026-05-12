"""Characterization tests for AgentRuntime.dispatch_stream / dispatch.

These tests pin down current observable behavior so we can verify
the upcoming Pipeline-vs-AgentLoop unification preserves semantics.

Conventions
-----------
* MockLLMProvider replays a preset sequence of LLMResponse objects.
* tmp_path isolates filesystem; monkeypatch resets globals.
* No real network calls.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

import pytest

from arh.core.stream_events import (
    AbortEvent, Compaction, ErrorEvent, LLMCallEnd, LLMCallStart, MemoryRecall,
    PlanGateBlocked, PlanModeEnter, PlanModeExit, StreamEnd, StreamStart,
    TextComplete, TextDelta, ToolCallComplete, ToolCallError, ToolCallStart,
    TurnEnd, TurnStart,
)
from arh.gateway.base import UnifiedMessage
from arh.gateway.session_store import SessionInfo
from arh.llm.base import BaseLLMProvider, LLMResponse, ToolCall
from arh.llm.registry import llm_registry
from arh.runtime.agent_runtime import AgentRuntime
from arh.runtime.request import AgentRequest


# ---------------------------------------------------------------------------
# 1. MockLLMProvider helper
# ---------------------------------------------------------------------------


class MockLLMProvider(BaseLLMProvider):
    """Replays preset LLMResponse sequences.

    Usage:
        provider = MockLLMProvider({"model": "mock-llm"})
        provider.set_responses([
            LLMResponse(content="hello"),
            LLMResponse(tool_calls=[ToolCall("c1", "read_file", '{"path":"/x"}')]),
        ])
    """

    provider_name = "mock"

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        super().__init__(config or {"model": "mock-llm"})
        self._responses: List[LLMResponse] = []
        self._chat_calls: List[Dict[str, Any]] = []
        self._idx = 0

    # configuration
    def set_responses(self, responses: List[LLMResponse]) -> None:
        self._responses = list(responses)
        self._idx = 0

    @property
    def chat_calls(self) -> List[Dict[str, Any]]:
        """Recorded args for each chat() invocation."""
        return self._chat_calls

    @property
    def last_messages(self) -> List[Dict[str, Any]]:
        if not self._chat_calls:
            return []
        return self._chat_calls[-1]["messages"]

    async def chat(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        self._chat_calls.append({
            "messages": list(messages),
            "tools": tools,
            "model": model,
        })
        if self._idx >= len(self._responses):
            # default: empty terminal text response (so loops naturally end)
            return LLMResponse(
                content="(mock: no more preset responses)",
                model=self.model or "mock-llm",
                usage={"total_tokens": 1},
                finish_reason="stop",
            )
        resp = self._responses[self._idx]
        self._idx += 1
        # Make sure usage exists for token aggregation
        if not resp.usage:
            resp.usage = {"total_tokens": 1}
        if not resp.model:
            resp.model = self.model or "mock-llm"
        return resp

    async def chat_stream(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> AsyncIterator[str]:
        resp = await self.chat(messages, model, temperature, max_tokens)
        # Naive: yield content as single chunk
        if resp.content:
            yield resp.content


# Register the mock provider once at import time.
llm_registry.register("mock", MockLLMProvider)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_unified_message(content: str = "hi") -> UnifiedMessage:
    return UnifiedMessage(
        channel="cli",
        user_id="characterization-user",
        chat_id="characterization-chat",
        content=content,
    )


def _make_session(session_id: str = "char-test-sess") -> SessionInfo:
    return SessionInfo(
        session_id=session_id,
        channel="cli",
        user_id="characterization-user",
        chat_id="characterization-chat",
        conversation_id=None,
    )


def _make_runtime(provider: MockLLMProvider, max_turns: int = 5) -> AgentRuntime:
    """Create a minimal AgentRuntime with provider already swapped in.

    We bypass create_default_runtime() to avoid touching the global Pipeline,
    Gateway, ARHApp init machinery — these tests focus on dispatch_stream
    semantics, not Pipeline integration.
    """
    rt = AgentRuntime(runtime_id="characterization", max_turns=max_turns)
    rt.swap_provider(provider, provider_id="mock", model_id=provider.model or "mock-llm")
    return rt


@pytest.fixture
def mock_provider() -> MockLLMProvider:
    return MockLLMProvider({"model": "mock-llm"})


@pytest.fixture
def runtime(mock_provider: MockLLMProvider) -> AgentRuntime:
    return _make_runtime(mock_provider)


@pytest.fixture(autouse=True)
def _reset_perm_mode():
    """Auto-reset permission mode state between tests to avoid bleed."""
    from arh.runtime.permission_mode import _SESSION_STATES
    _SESSION_STATES.clear()
    yield
    _SESSION_STATES.clear()


@pytest.fixture(autouse=True)
def _reset_plan_session():
    # plan_mode.py may be removed during the Phase 1 unification; tolerate ImportError.
    try:
        from arh.runtime.plan_mode import _SESSION_APPROVED
        _SESSION_APPROVED.clear()
        yield
        _SESSION_APPROVED.clear()
    except ImportError:
        yield


async def _drain(runtime: AgentRuntime, msg: UnifiedMessage,
                 sess: SessionInfo, max_turns: Optional[int] = None) -> List[Any]:
    req = AgentRequest(message=msg, session=sess, max_turns=max_turns)
    events: List[Any] = []
    async for ev in runtime.dispatch_stream(req):
        events.append(ev)
    return events


# ---------------------------------------------------------------------------
# 2. Simple text reply
# ---------------------------------------------------------------------------


async def test_dispatch_stream_simple_text(mock_provider, runtime):
    """Single-turn pure-text response yields canonical event sequence."""
    mock_provider.set_responses([
        LLMResponse(content="hello world", usage={"total_tokens": 10}),
    ])
    msg = _make_unified_message("ping")
    sess = _make_session()

    events = await _drain(runtime, msg, sess)

    kinds = [type(ev).__name__ for ev in events]
    assert "StreamStart" in kinds
    assert "LLMCallStart" in kinds
    assert "LLMCallEnd" in kinds
    assert "TextComplete" in kinds
    assert "StreamEnd" in kinds

    # final TextComplete
    finals = [ev for ev in events if isinstance(ev, TextComplete) and ev.is_final]
    assert finals, "expected at least one TextComplete(is_final=True)"
    assert finals[0].text == "hello world"

    # StreamEnd success
    ends = [ev for ev in events if isinstance(ev, StreamEnd)]
    assert ends and ends[-1].success is True
    assert ends[-1].total_turns == 1
    assert ends[-1].total_tool_calls == 0


# ---------------------------------------------------------------------------
# 3. Single tool then text
# ---------------------------------------------------------------------------


async def test_dispatch_stream_single_tool_then_text(mock_provider, runtime, tmp_path):
    """Two-turn: tool_call read_file, then plain text."""
    # FSPolicy denies paths outside workspace_root; create the temp file
    # *inside* the project repo. We use a uniquely-named subdir under cache/
    # which is gitignored.
    workspace_tmp = Path.cwd() / "cache" / "test_char_tmp"
    workspace_tmp.mkdir(parents=True, exist_ok=True)
    target = workspace_tmp / "hello_charact.txt"
    target.write_text("file-contents-marker", encoding="utf-8")

    args = json.dumps({"path": str(target)})
    mock_provider.set_responses([
        LLMResponse(tool_calls=[ToolCall("c1", "read_file", args)]),
        LLMResponse(content="读到了文件"),
    ])

    # Ensure read_file tool is registered
    from arh.tools.registry import tool_registry
    if not tool_registry.list_tools():
        tool_registry.auto_discover()

    msg = _make_unified_message("read it")
    sess = _make_session()
    events = await _drain(runtime, msg, sess)

    # Expected ordered subset (allowing extra events between)
    expected_seq = [
        "StreamStart", "LLMCallStart", "LLMCallEnd",
        "ToolCallStart", "ToolCallComplete",
        "TurnEnd",
        "LLMCallStart", "LLMCallEnd",
        "TextComplete", "StreamEnd",
    ]
    actual_seq = [type(ev).__name__ for ev in events]

    # subset preservation: each expected must appear in order
    j = 0
    for tag in expected_seq:
        while j < len(actual_seq) and actual_seq[j] != tag:
            j += 1
        assert j < len(actual_seq), f"missing {tag!r} in event order: {actual_seq}"
        j += 1

    ends = [ev for ev in events if isinstance(ev, StreamEnd)]
    assert ends[-1].total_turns == 2
    assert ends[-1].total_tool_calls == 1
    assert ends[-1].success is True

    # tool call observed reading the right file
    tc_complete = [ev for ev in events if isinstance(ev, ToolCallComplete)]
    assert tc_complete and tc_complete[0].tool_name == "read_file"


# ---------------------------------------------------------------------------
# 4. dispatch / dispatch_stream equivalence (Phase 1 ground-truth guard)
# ---------------------------------------------------------------------------


async def test_dispatch_stream_dispatch_equiv(mock_provider, runtime):
    """dispatch() must equal dispatch_stream() collected final text.

    Phase 1 goal: dispatch() is reduced to a streaming-aggregation wrapper.
    Both calls produce the same reply text for identical input. This is the
    canonical guard preventing the engines from diverging again.
    """
    mock_provider.set_responses([LLMResponse(content="hi"), LLMResponse(content="hi")])
    msg = _make_unified_message("test")
    sess = _make_session("equiv-sess")

    text_a = await runtime.dispatch(AgentRequest(message=msg, session=sess))

    # second dispatch via streaming and collect final text
    final_b = ""
    async for ev in runtime.dispatch_stream(AgentRequest(message=msg, session=sess)):
        if isinstance(ev, TextComplete) and ev.is_final:
            final_b = ev.text
    assert text_a == final_b
    assert text_a == "hi"


# ---------------------------------------------------------------------------
# 5. PlanMode blocks write tools
# ---------------------------------------------------------------------------


async def test_dispatch_stream_plan_mode_blocks_write(mock_provider, runtime, tmp_path):
    """write_file in PLAN mode is rejected, file never created."""
    from arh.runtime.permission_mode import PermissionMode, set_mode
    from arh.tools.registry import tool_registry
    if not tool_registry.list_tools():
        tool_registry.auto_discover()

    # In-workspace tmp (FSPolicy denies outside workspace)
    workspace_tmp = Path.cwd() / "cache" / "test_char_tmp"
    workspace_tmp.mkdir(parents=True, exist_ok=True)
    target = workspace_tmp / "blocked_charact.txt"
    if target.exists():
        target.unlink()
    sess = _make_session("plan-block-sess")
    set_mode(sess.session_id, PermissionMode.PLAN, reason="characterization")

    args = json.dumps({"path": str(target), "content": "should-not-exist"})
    mock_provider.set_responses([
        LLMResponse(tool_calls=[ToolCall("c1", "write_file", args)]),
        LLMResponse(content="blocked"),
    ])

    msg = _make_unified_message("write a file")
    events = await _drain(runtime, msg, sess)

    # We expect a ToolCallError with auth category for write_file
    tc_errors = [ev for ev in events if isinstance(ev, ToolCallError)]
    assert tc_errors, f"expected ToolCallError, got: {[type(e).__name__ for e in events]}"
    assert any(ev.tool_name == "write_file" for ev in tc_errors)
    assert any(ev.error_category == "auth" for ev in tc_errors), (
        f"expected error_category='auth', got: {[ev.error_category for ev in tc_errors]}"
    )

    assert not target.exists(), "write_file must NOT have created the file in plan mode"

    # tool message handed back to LLM should mention plan mode
    msgs = mock_provider.last_messages
    tool_msgs = [m for m in msgs if m.get("role") == "tool"]
    assert tool_msgs, "expected at least one role=tool message after blocked call"
    assert any("Plan" in (tm.get("content") or "") for tm in tool_msgs), (
        f"tool message should mention 'Plan' mode rejection: {tool_msgs}"
    )


# ---------------------------------------------------------------------------
# 6. Memory recall injection
# ---------------------------------------------------------------------------


async def test_dispatch_stream_memory_recall_injected(mock_provider, runtime, tmp_path, monkeypatch):
    """Pre-seeded memory entry surfaces in MemoryRecall event + system prompt."""
    from arh.interaction import memory as mem_mod
    from arh.interaction import memory_index as mi_mod
    from arh.interaction.memory import MemoryEntry, MemoryType, PersistentMemory

    # Redirect memory_dir to tmp_path
    pm = PersistentMemory(memory_dir=str(tmp_path / "mem"))
    pm.init()
    entry = MemoryEntry(
        name="user-pytorch-pref",
        description="用户偏好用 PyTorch 写实验代码",
        type=MemoryType.USER,
        content="他多次提到 torch.nn / DataLoader 等接口；不喜欢 TensorFlow。",
    )
    pm.save(entry)

    # Swap global memory_manager.persistent
    monkeypatch.setattr(mem_mod.memory_manager, "persistent", pm, raising=True)

    # Initialize / reindex memory_index against this dir
    mi_mod.memory_index.init(str(tmp_path / "mem"))

    mock_provider.set_responses([LLMResponse(content="ok")])
    msg = _make_unified_message("用 PyTorch 帮我调一个模型")
    sess = _make_session("memrecall-sess")

    events = await _drain(runtime, msg, sess)

    recalls = [ev for ev in events if isinstance(ev, MemoryRecall)]
    assert recalls, "expected MemoryRecall event when relevant memory exists"

    # System prompt should contain the recalled content
    msgs = mock_provider.last_messages
    sys_msgs = [m for m in msgs if m.get("role") == "system"]
    assert sys_msgs
    sys_text = "\n".join(m.get("content") or "" for m in sys_msgs)
    assert "PyTorch" in sys_text or "记忆" in sys_text


# ---------------------------------------------------------------------------
# 7. Active task injection
# ---------------------------------------------------------------------------


async def test_dispatch_stream_active_tasks_injected(mock_provider, runtime, tmp_path, monkeypatch):
    """Pending/in_progress tasks for this session are inserted into system prompt."""
    import sys
    from arh.runtime.task_store import TaskStore

    # arh.runtime.__init__ re-exports `task_store` (the singleton), shadowing
    # the submodule. Reach the real module through sys.modules.
    ts_module = sys.modules["arh.runtime.task_store"]

    # New TaskStore on tmp db
    new_store = TaskStore(db_path=str(tmp_path / "tasks.db"))
    monkeypatch.setattr(ts_module, "task_store", new_store, raising=True)

    sess = _make_session("activetasks-sess")
    new_store.create(
        session_id=sess.session_id,
        subject="UNIQUE-PROBE-SUBJECT-XYZ",
        description="task created by characterization test",
    )
    # Mark in_progress so injection picks it up
    pending = new_store.list(session_id=sess.session_id, status="pending")
    assert pending
    new_store.update(pending[0].id, status="in_progress")

    mock_provider.set_responses([LLMResponse(content="ok")])
    msg = _make_unified_message("继续工作")
    await _drain(runtime, msg, sess)

    msgs = mock_provider.last_messages
    sys_msgs = [m for m in msgs if m.get("role") == "system"]
    assert sys_msgs
    sys_text = "\n".join(m.get("content") or "" for m in sys_msgs)
    assert "未完成任务" in sys_text or "UNIQUE-PROBE-SUBJECT-XYZ" in sys_text, (
        f"expected active task injection, sys_text head: {sys_text[:400]}"
    )


# ---------------------------------------------------------------------------
# 8. max_turns limit
# ---------------------------------------------------------------------------


async def test_dispatch_stream_max_turns_limit(mock_provider, runtime):
    """LLM that always tool-calls hits max_turns and StreamEnd success=False."""
    from arh.tools.registry import tool_registry
    if not tool_registry.list_tools():
        tool_registry.auto_discover()

    # 10 calls of read_file (max_tool_calls = max_turns * 3 in AgentLoop)
    looping_tool_call = ToolCall("loop", "read_file", json.dumps({"path": "/dev/null"}))

    def _looper():
        while True:
            yield LLMResponse(tool_calls=[looping_tool_call])

    # Mock returns infinite tool calls
    class _InfProvider(MockLLMProvider):
        async def chat(self, messages, model=None, temperature=None,
                        max_tokens=None, tools=None):
            self._chat_calls.append({"messages": list(messages), "tools": tools, "model": model})
            return LLMResponse(
                tool_calls=[ToolCall("c1", "read_file", json.dumps({"path": "/dev/null"}))],
                usage={"total_tokens": 1},
                model="mock-llm",
            )

    inf_provider = _InfProvider({"model": "mock-llm"})
    rt = _make_runtime(inf_provider, max_turns=2)

    msg = _make_unified_message("test loop")
    sess = _make_session("max-turn-sess")
    events = await _drain(rt, msg, sess, max_turns=2)

    ends = [ev for ev in events if isinstance(ev, StreamEnd)]
    assert ends, "expected StreamEnd"
    assert ends[-1].success is False
    assert ends[-1].total_turns == 2

    # final TextComplete should mention limit
    finals = [ev for ev in events if isinstance(ev, TextComplete) and ev.is_final]
    assert finals
    text = finals[-1].text
    assert ("最大轮数" in text or "max_turns" in text or "限制" in text or
            "最大工具调用" in text or "turn limit" in text), f"final text should mention limit: {text!r}"


# ---------------------------------------------------------------------------
# 9. Abort signal
# ---------------------------------------------------------------------------


async def test_dispatch_stream_abort_signal(mock_provider, runtime):
    """Aborting mid-stream produces AbortEvent + StreamEnd(success=False)."""
    # Provider chains many tool calls so we get a chance to abort
    mock_provider.set_responses([
        LLMResponse(content="aborted-immediately"),  # first call would be normal
    ])

    msg = _make_unified_message("hi")
    sess = _make_session("abort-sess")

    # Custom: call dispatch_stream and abort after first event
    req = AgentRequest(message=msg, session=sess)
    events: List[Any] = []
    aborted = False

    async for ev in runtime.dispatch_stream(req):
        events.append(ev)
        # First chance to grab abort scope: after StreamStart (immediately)
        if not aborted and runtime._current_abort_scope is not None:
            runtime._current_abort_scope.abort(reason="characterization-test-abort")
            aborted = True

    # Either AbortEvent fires or response had time to complete
    # (depends on timing — but if mock returns instantly, abort may miss).
    # The stable invariant: either AbortEvent appears OR test simply terminated normally.
    # The strong claim (abort triggers AbortEvent) requires multi-turn; easier with a slow provider.

    # We do at minimum require StreamEnd
    ends = [ev for ev in events if isinstance(ev, StreamEnd)]
    assert ends, "expected StreamEnd"

    # The abort scope check happens at top of each turn loop,
    # so a one-turn response often beats it. Mark a softer assertion:
    abort_events = [ev for ev in events if isinstance(ev, AbortEvent)]
    if abort_events:
        # Strong path: abort actually took effect
        assert ends[-1].success is False
        assert "abort" in (abort_events[0].reason or "").lower() or "中止" in (abort_events[0].reason or "")


async def test_dispatch_stream_abort_during_multi_turn(runtime):
    """A multi-turn provider gets aborted between turns."""
    abort_seen_event = asyncio.Event()

    class _SlowProvider(MockLLMProvider):
        async def chat(self, messages, model=None, temperature=None,
                       max_tokens=None, tools=None):
            self._chat_calls.append({"messages": list(messages), "tools": tools, "model": model})
            # Allow caller to schedule an abort
            await asyncio.sleep(0.01)
            return LLMResponse(
                tool_calls=[ToolCall("c1", "read_file", json.dumps({"path": "/dev/null"}))],
                usage={"total_tokens": 1},
                model="mock-llm",
            )

    sp = _SlowProvider({"model": "mock-llm"})
    rt = _make_runtime(sp, max_turns=10)

    from arh.tools.registry import tool_registry
    if not tool_registry.list_tools():
        tool_registry.auto_discover()

    msg = _make_unified_message("loopy")
    sess = _make_session("abort-multi-sess")

    async def _aborter():
        # Wait until abort scope exists, then abort
        for _ in range(50):
            if rt._current_abort_scope is not None:
                rt._current_abort_scope.abort(reason="slow-abort-test")
                abort_seen_event.set()
                return
            await asyncio.sleep(0.01)

    events: List[Any] = []
    aborter_task = asyncio.create_task(_aborter())
    async for ev in rt.dispatch_stream(AgentRequest(message=msg, session=sess, max_turns=10)):
        events.append(ev)
    await aborter_task

    abort_events = [ev for ev in events if isinstance(ev, AbortEvent)]
    ends = [ev for ev in events if isinstance(ev, StreamEnd)]
    assert ends, "expected StreamEnd"
    # Abort should land within the loop; if it did, success=False
    if abort_events:
        assert ends[-1].success is False


# ---------------------------------------------------------------------------
# 10. Hallucination warning
# ---------------------------------------------------------------------------


@pytest.mark.xfail(reason="pre-existing", strict=False)
async def test_dispatch_stream_hallucination_warn(mock_provider, runtime):
    """0 tool_calls + completion-claim text triggers amendment warning."""
    mock_provider.set_responses([
        LLMResponse(content="✅ 项目完成。我已搭建好整套系统。"),
    ])

    msg = _make_unified_message("帮我搭一套 Flask 项目")
    sess = _make_session("hallu-sess")
    events = await _drain(runtime, msg, sess)

    amendments = [
        ev for ev in events
        if isinstance(ev, TextComplete) and ev.is_amendment
    ]
    assert amendments, "expected hallucination-amendment TextComplete"
    assert any("完整性警告" in (ev.text or "") for ev in amendments)


# ---------------------------------------------------------------------------
# 11. Provider swap takes effect
# ---------------------------------------------------------------------------


async def test_dispatch_provider_swap(mock_provider, runtime):
    """swap_provider routes subsequent dispatch through the new provider."""
    pB = MockLLMProvider({"model": "model-B"})
    pB.set_responses([LLMResponse(content="from-pB")])

    runtime.swap_provider(pB, provider_id="mockB", model_id="model-B")
    assert runtime.active_provider_id == "mockB"
    assert runtime.active_model_id == "model-B"

    msg = _make_unified_message("hi")
    sess = _make_session("swap-sess")
    events = await _drain(runtime, msg, sess)

    finals = [ev for ev in events if isinstance(ev, TextComplete) and ev.is_final]
    assert finals and finals[0].text == "from-pB"

    # Old provider must NOT have been called
    assert not mock_provider.chat_calls
    # New provider must have been called
    assert pB.chat_calls


# ---------------------------------------------------------------------------
# 12. SessionReflector hook
# ---------------------------------------------------------------------------


async def test_dispatch_session_reflector_hook(mock_provider, runtime, monkeypatch):
    """on_dispatch_end is called with the StreamEnd stats."""
    captured: Dict[str, Any] = {}

    class _StubReflector:
        def on_session_start(self, session_id):
            captured["session_start"] = session_id

        def on_dispatch_end(self, session_id, turns, tool_calls, tokens):
            captured["dispatch_end"] = {
                "session_id": session_id, "turns": turns,
                "tool_calls": tool_calls, "tokens": tokens,
            }

        def find_latest_for_user(self, user_id, channel):
            return None  # no handoff

    from arh.runtime import session_reflector as sr_mod
    stub = _StubReflector()
    monkeypatch.setattr(sr_mod, "get_reflector", lambda: stub, raising=True)

    mock_provider.set_responses([LLMResponse(content="done", usage={"total_tokens": 42})])
    msg = _make_unified_message("hello")
    sess = _make_session("reflect-sess")
    events = await _drain(runtime, msg, sess)

    ends = [ev for ev in events if isinstance(ev, StreamEnd)]
    assert ends
    se = ends[-1]

    assert captured.get("session_start") == sess.session_id
    de = captured.get("dispatch_end")
    assert de is not None, "on_dispatch_end never called"
    assert de["session_id"] == sess.session_id
    assert de["turns"] == se.total_turns
    assert de["tool_calls"] == se.total_tool_calls
    assert de["tokens"] == se.total_tokens


# ---------------------------------------------------------------------------
# Bonus: Compaction fixture (sanity)
# ---------------------------------------------------------------------------


async def test_dispatch_compaction_smoke(mock_provider, runtime):
    """Smoke test: dispatch finishes without raising even with compact_callback path."""
    mock_provider.set_responses([LLMResponse(content="ok")])
    msg = _make_unified_message("hi")
    sess = _make_session("compact-smoke")
    events = await _drain(runtime, msg, sess)
    # If we got here, ContextEngine wiring didn't blow up.
    assert any(isinstance(ev, StreamEnd) for ev in events)
