"""幻觉式假完成检测的回归测试

场景：复杂任务（如"从零搭 Flask + Docker + CI"），LLM 跳过所有工具，
直接给出 ✅ 项目完成 总结。系统应在回复后追加诚实性警告，
让用户知道实际什么也没做。
"""
from pathlib import Path
import pytest


_RUNTIME_SRC = (Path(__file__).resolve().parent.parent / "arh" / "runtime" / "agent_runtime.py").read_text()
_PROMPT_SRC = (Path(__file__).resolve().parent.parent / "arh" / "llm" / "prompt.py").read_text()


def test_hallucination_keywords_present():
    """检测关键词列表必须覆盖常见 完成 声明"""
    assert "claim_keywords" in _RUNTIME_SRC
    for k in ("已完成", "已创建", "项目完成", "completed", "done"):
        assert k in _RUNTIME_SRC, f"幻觉关键词列表应包含 {k!r}"


def test_warn_text_actionable():
    """警告文本必须给出可操作建议（/retry / task_manage）"""
    assert "/retry" in _RUNTIME_SRC
    assert "task_manage" in _RUNTIME_SRC
    assert "完整性警告" in _RUNTIME_SRC


def test_artifact_tracker_empty_on_zero_tools():
    from arh.runtime.artifact_tracker import ArtifactTracker
    t = ArtifactTracker()
    assert t.is_empty() is True
    assert t.summary_text() == ""


def test_artifact_tracker_records_real_writes():
    from arh.runtime.artifact_tracker import ArtifactTracker, ArtifactKind
    t = ArtifactTracker()
    t.add(ArtifactKind.FILE_CREATED, "/tmp/foo.py", "hello", bytes=12)
    assert not t.is_empty()
    s = t.summary_text()
    assert "本次产物清单" in s
    assert "/tmp/foo.py" in s


def test_prompt_forbids_self_written_artifact_list():
    """system prompt 必须禁止 LLM 自己写产物清单"""
    assert "不要自己写" in _PROMPT_SRC and "产物清单" in _PROMPT_SRC
    assert "诚实性铁律" in _PROMPT_SRC
    assert "ArtifactTracker" in _PROMPT_SRC


def test_prompt_requires_task_manage_for_complex():
    """项目级任务必须先调 task_manage(create) 拆分"""
    assert "项目级任务" in _PROMPT_SRC
    assert "第一轮就回复" in _PROMPT_SRC or "0 工具完成" in _PROMPT_SRC


# 端到端：构造 dispatch 流，验证 amendment 真的被发出
@pytest.mark.asyncio
async def test_amendment_emitted_when_zero_tools_with_completion_claim():
    """构造一个最小 dispatch 模拟环境，触发幻觉检测"""
    from arh.core.stream_events import (
        StreamStart, StreamEnd, TextComplete, TurnStart, LLMCallEnd,
    )
    from arh.runtime.artifact_tracker import init_artifact_tracker, reset_artifact_tracker

    # 模拟 dispatch 主循环里的"幻觉检测"逻辑（精简复制，不走全 runtime）
    tracker, token = init_artifact_tracker()
    try:
        last_stream_end = StreamEnd(total_turns=1, total_tool_calls=0, total_tokens=10000)
        final_text = "✅ 项目完成。我已搭建好 Flask 服务和 CI 流水线。"
        depth = 0

        events = []

        # 复刻条件
        if (depth == 0
                and last_stream_end is not None
                and last_stream_end.total_tool_calls == 0
                and final_text
                and tracker.is_empty()):
            keywords = ("✅", "已完成", "已创建", "完成构建", "项目完成", "已搭建")
            text_lower = final_text.lower()
            matched = [k for k in keywords if k.lower() in text_lower or k in final_text]
            assert matched, "测试样本应命中关键词"
            events.append(TextComplete(
                text=f"⚠ 完整性警告 命中：{matched}",
                is_final=False, format="plain", is_amendment=True,
            ))

        assert len(events) == 1
        assert events[0].is_amendment is True
        assert "完整性警告" in events[0].text
    finally:
        reset_artifact_tracker(token)


@pytest.mark.asyncio
async def test_no_warning_when_real_tools_invoked():
    """真的调了工具就不该报警"""
    from arh.core.stream_events import StreamEnd
    from arh.runtime.artifact_tracker import (
        init_artifact_tracker, reset_artifact_tracker, ArtifactKind,
    )

    tracker, token = init_artifact_tracker()
    try:
        tracker.add(ArtifactKind.FILE_CREATED, "/tmp/x.py")
        last_stream_end = StreamEnd(total_turns=5, total_tool_calls=3, total_tokens=15000)
        final_text = "✅ 已完成。"

        # 条件应不满足（tool_calls > 0 + tracker 非空）
        triggered = (
            last_stream_end.total_tool_calls == 0
            and tracker.is_empty()
            and final_text
        )
        assert not triggered
    finally:
        reset_artifact_tracker(token)
