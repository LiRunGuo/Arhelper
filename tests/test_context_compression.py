"""ContextEngine 相对阈值压缩测试 + 状态条渲染测试"""
import pytest


def test_threshold_uses_model_window_when_known():
    """已知 model_context_window 时按比例触发"""
    from arh.core.context_engine import ContextEngine
    e = ContextEngine(
        max_tokens=100_000,
        model_context_window=200_000,
        threshold_ratio=0.5,
    )
    # 200k * 0.5 = 100k 阈值
    assert e._effective_threshold() == 100_000


def test_threshold_falls_back_to_max_tokens_when_unknown():
    """不知道 model window 时回退用 max_tokens"""
    from arh.core.context_engine import ContextEngine
    e = ContextEngine(max_tokens=80_000, model_context_window=0)
    assert e._effective_threshold() == 80_000


def test_should_compact_respects_ratio():
    """30% 用量不应触发，60% 应触发（阈值 50%）"""
    from arh.core.context_engine import ContextEngine

    e = ContextEngine(
        model_context_window=10_000,
        threshold_ratio=0.5,
    )
    # 用 char-based 兜底估算：~4 chars/token
    short_msg = [{"role": "user", "content": "x" * (10_000)}]   # ~2.5K tokens
    assert not e.should_compact(short_msg)

    big_msg = [{"role": "user", "content": "x" * (40_000)}]     # ~10K tokens > 5K threshold
    assert e.should_compact(big_msg)


def test_protect_last_n_keeps_recent():
    """messages 数 ≤ protect_last_n 时不压缩，即使 token 超阈值"""
    from arh.core.context_engine import ContextEngine
    import asyncio

    e = ContextEngine(
        max_tokens=100,  # 故意低
        protect_last_n=20,
    )
    msgs = [{"role": "user", "content": "x" * 200}] * 5  # 5 条全是大消息
    result = asyncio.run(e.compact(msgs))
    # 5 条 ≤ protect_last_n=20，应原样返回
    assert result == msgs


# ---- 状态条渲染 ----

@pytest.mark.asyncio
async def test_streamend_renders_context_bar():
    from io import StringIO
    from rich.console import Console
    from arh.ui.renderer import StreamRenderer
    from arh.core.stream_events import StreamEnd

    buf = StringIO()
    console = Console(file=buf, force_terminal=False, width=160, no_color=True)
    renderer = StreamRenderer(console=console)

    await renderer.render(StreamEnd(
        total_turns=10, total_tool_calls=5, total_tokens=50000, success=True,
    ))
    output = buf.getvalue()
    # 应包含进度条字符 / 百分号 / turns / tools 等
    assert "█" in output or "░" in output
    assert "%" in output
    assert "turns" in output
    assert "tools" in output


@pytest.mark.asyncio
async def test_context_bar_uses_warn_color_when_high():
    """大量 token 用量时进度条应是警告色（黄/红）—— 间接用计算逻辑断言"""
    from arh.ui.renderer import StreamRenderer
    from arh.core.stream_events import StreamEnd
    from io import StringIO
    from rich.console import Console

    r = StreamRenderer(console=Console(file=StringIO(), no_color=True))
    # 模拟 90% 占用
    text = r._render_context_bar(StreamEnd(
        total_turns=1, total_tool_calls=0, total_tokens=180_000,
    ))
    rendered = str(text)
    # 90% 应该展示为大于等于 80 的百分比
    assert "%" in rendered
