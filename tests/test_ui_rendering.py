"""
UI 渲染测试 —— 验证 Enter 修复 + plain/markdown 两种 TextComplete 格式
"""
import asyncio
import pytest


@pytest.mark.asyncio
async def test_enter_key_binding():
    """PromptSession 的 Enter 应绑定到 _enter（立即提交）"""
    from arh.gateway.cli.adapter import _try_load_prompt_session
    session = _try_load_prompt_session(
        history_path="/tmp/_test_arh_enter_hist",
        multiline=True,
    )
    assert session is not None, "PromptSession 应能创建"
    assert session.multiline is True

    kb = session.key_bindings
    assert kb is not None

    # 找 Enter (ControlM) 的 binding
    enter_bindings = [
        b for b in kb.bindings
        if len(b.keys) == 1 and str(b.keys[0]) == "Keys.ControlM"
    ]
    assert len(enter_bindings) == 1, "Enter 键应有且仅有一个绑定"
    # handler 名应该是 _enter（立即提交）
    assert enter_bindings[0].handler.__name__ == "_enter"


@pytest.mark.asyncio
async def test_esc_enter_inserts_newline():
    """Esc+Enter 应绑定到 _esc_enter（插入换行）"""
    from arh.gateway.cli.adapter import _try_load_prompt_session
    session = _try_load_prompt_session(history_path="/tmp/_test_arh_esc_hist", multiline=True)
    kb = session.key_bindings
    # 找 Escape + ControlM 组合
    esc_enter = [
        b for b in kb.bindings
        if len(b.keys) == 2
        and str(b.keys[0]) == "Keys.Escape"
        and str(b.keys[1]) == "Keys.ControlM"
    ]
    assert len(esc_enter) == 1
    assert esc_enter[0].handler.__name__ == "_esc_enter"


@pytest.mark.asyncio
async def test_textcomplete_has_format_field():
    """TextComplete 必须有 format 字段（默认 markdown）"""
    from arh.core.stream_events import TextComplete
    ev = TextComplete(text="test")
    assert hasattr(ev, "format")
    assert ev.format == "markdown"

    ev2 = TextComplete(text="test", format="plain")
    assert ev2.format == "plain"


@pytest.mark.asyncio
async def test_gateway_command_uses_plain_format():
    """gateway 命令短路路径应该用 format='plain'"""
    import inspect
    from arh.gateway.gateway import Gateway
    src = inspect.getsource(Gateway._make_stream_handler)
    # 应该包含 format="plain" 这个参数
    assert 'format="plain"' in src or "format='plain'" in src, \
        "gateway 命令路径应该把 TextComplete 标记为 format='plain'"


@pytest.mark.asyncio
async def test_plain_to_rich_text_preserves_newlines():
    """_plain_to_rich_text 保留换行"""
    from arh.ui.renderer import StreamRenderer
    text = "line1\nline2\nline3"
    rich_text = StreamRenderer._plain_to_rich_text(text)
    plain = rich_text.plain
    assert plain == text, f"换行应保留：{plain!r} vs {text!r}"


@pytest.mark.asyncio
async def test_plain_to_rich_text_handles_bold_and_code():
    """_plain_to_rich_text 处理 **bold** 和 `code`"""
    from arh.ui.renderer import StreamRenderer
    rich_text = StreamRenderer._plain_to_rich_text("hello **world** and `code`")
    plain = rich_text.plain
    # 标记符应被去除，内容保留
    assert "hello world and code" == plain


@pytest.mark.asyncio
async def test_renderer_plain_vs_markdown_path():
    """TextComplete(format=plain) 走 plain 路径；format=markdown 走 Markdown"""
    from arh.ui.renderer import StreamRenderer
    from arh.core.stream_events import TextComplete
    from io import StringIO
    from rich.console import Console

    # 捕获输出
    buf = StringIO()
    console = Console(file=buf, force_terminal=False, width=80, legacy_windows=False)
    renderer = StreamRenderer(console=console, show_llm_turns=False)

    # plain 文本（/help 格式）
    await renderer.render(TextComplete(
        text="**Test Command**\n  /foo - does something",
        is_final=True,
        format="plain",
    ))
    plain_out = buf.getvalue()

    # markdown 文本
    buf2 = StringIO()
    console2 = Console(file=buf2, force_terminal=False, width=80, legacy_windows=False)
    renderer2 = StreamRenderer(console=console2, show_llm_turns=False)
    await renderer2.render(TextComplete(
        text="# Heading\n\nSome **bold** text",
        is_final=True,
        format="markdown",
    ))
    md_out = buf2.getvalue()

    # 都有输出
    assert len(plain_out) > 0
    assert len(md_out) > 0
    # plain 应包含原 /foo
    assert "/foo" in plain_out


# =========== 回归测试：Rule UnboundLocalError ============

@pytest.mark.asyncio
async def test_turnstart_does_not_crash_rule():
    """Regression test #1: TurnStart with turn>1 must not raise.

    Historical bug: render() had `from rich.rule import Rule` deep in the
    method body, which made Python treat Rule as a local variable, causing
    UnboundLocalError when earlier branches referenced it.

    Current behavior (post-2026-05): TurnStart for turn>1 only emits a
    single blank line — the turn number is shown on the LLMCallEnd
    summary line ('Turn N · Xms · Yt → calling tools') so we don't
    duplicate it here.
    """
    from arh.ui.renderer import StreamRenderer
    from arh.core.stream_events import TurnStart
    from io import StringIO
    from rich.console import Console

    buf = StringIO()
    console = Console(file=buf, force_terminal=False, width=80, legacy_windows=False)
    renderer = StreamRenderer(console=console, show_llm_turns=True)

    # turn>1 path — must not crash. Output should contain at least a newline.
    await renderer.render(TurnStart(turn=2))
    out = buf.getvalue()
    assert "\n" in out, f"expected at least a blank line for TurnStart(turn=2), got {out!r}"


@pytest.mark.asyncio
async def test_long_plain_doc_does_not_crash_rule():
    """回归测试 #2：长 plain 文档走 Rule 分支（无 Panel 模式）"""
    from arh.ui.renderer import StreamRenderer
    from arh.core.stream_events import TextComplete
    from io import StringIO
    from rich.console import Console

    buf = StringIO()
    console = Console(file=buf, force_terminal=False, width=80, legacy_windows=False)
    renderer = StreamRenderer(console=console, show_llm_turns=False)

    long_text = "**My Doc**\n" + "\n".join(f"line {i}" for i in range(30))
    await renderer.render(TextComplete(
        text=long_text, is_final=True, format="plain",
    ))
    out = buf.getvalue()
    assert "My Doc" in out
    assert "line 29" in out


@pytest.mark.asyncio
async def test_safe_reset_tolerates_invalid_token():
    """回归测试 #3：contextvar reset 跨 Context 时不应抛出"""
    from arh.runtime.current import (
        reset_current_runtime, reset_current_session, reset_file_ops,
    )
    from arh.runtime.artifact_tracker import reset_artifact_tracker
    from arh.runtime.permission_mode import reset_state as reset_perm_mode
    from arh.runtime.abort import reset_current_scope

    class InvalidToken:
        pass

    invalid = InvalidToken()
    # 以下每一个在原实现中都会抛 TypeError；修复后应全部吞掉
    for reset_fn in (
        reset_current_runtime, reset_current_session, reset_file_ops,
        reset_artifact_tracker, reset_perm_mode,
        reset_current_scope,
    ):
        try:
            reset_fn(invalid)
        except Exception as e:
            raise AssertionError(
                f"{reset_fn.__name__} 应该安全吞掉无效 token，但抛了 {type(e).__name__}: {e}"
            )


@pytest.mark.asyncio
async def test_adapter_isolates_render_errors():
    """回归测试 #4：单个 event 渲染失败不影响后续 event"""
    import sys
    from arh.gateway.cli.adapter import CLIAdapter
    from arh.core.stream_events import TurnStart, TextComplete
    from unittest.mock import AsyncMock, MagicMock

    adapter = CLIAdapter(config={})
    # 用一个故意出错的 renderer
    broken_renderer = MagicMock()
    async def broken_render(event):
        raise RuntimeError("故意的渲染错误")
    broken_renderer.render = broken_render
    adapter._stream_renderer = broken_renderer

    # render 不应传播异常
    await adapter.render_stream_event(TurnStart(turn=1))
    await adapter.render_stream_event(TextComplete(text="x", is_final=True))
    # 若走到这里说明错误被吞掉了


@pytest.mark.asyncio
async def test_textcomplete_has_is_amendment_field():
    """回归测试 #5：TextComplete 应有 is_amendment 字段（默认 False）"""
    from arh.core.stream_events import TextComplete
    ev = TextComplete(text="hi", is_final=True)
    assert hasattr(ev, "is_amendment")
    assert ev.is_amendment is False
    ev2 = TextComplete(text="补充", is_final=False, is_amendment=True)
    assert ev2.is_amendment is True


@pytest.mark.asyncio
async def test_amendment_renders_without_full_panel():
    """回归测试 #6：is_amendment=True 的 TextComplete 应走轻量补充分支
    而不是再画一个完整 Panel（修复"回复两次"的 bug）"""
    from io import StringIO
    from rich.console import Console
    from arh.ui.renderer import StreamRenderer
    from arh.core.stream_events import TextComplete

    buf = StringIO()
    console = Console(file=buf, force_terminal=False, width=120)
    renderer = StreamRenderer(console=console)

    # 先渲染正常 final reply
    await renderer.render(TextComplete(
        text="这是完整回复", is_final=True, format="markdown",
    ))
    # 再发 amendment
    await renderer.render(TextComplete(
        text="📄 创建文件: /tmp/a.py",
        is_final=False,
        format="plain",
        is_amendment=True,
    ))

    output = buf.getvalue()
    # amendment 文本应出现
    assert "创建文件" in output
    # 关键断言：只应有一个 ARH Panel 标题（主回复那个），amendment 不得再生成
    assert output.count("ARH") <= 2  # 允许 Panel title + amendment 中的 ICON 标识
    # 应包含 "补充" 字样作为 Rule 标签
    assert "补充" in output


@pytest.mark.asyncio
async def test_toolcallerror_has_duration_ms():
    """回归 #1：ToolCallError 必须有 duration_ms 字段（默认 0），
    否则 renderer 会在工具失败时崩溃并把 traceback 打到用户屏幕"""
    from arh.core.stream_events import ToolCallError
    e = ToolCallError(tool_call_id="x", tool_name="read_file", error="not found")
    assert hasattr(e, "duration_ms")
    assert e.duration_ms == 0
    e2 = ToolCallError(
        tool_call_id="y", tool_name="read_file", error="not found",
        duration_ms=123,
    )
    assert e2.duration_ms == 123


@pytest.mark.asyncio
async def test_renderer_handles_toolcallerror_without_crash():
    """回归 #1（直接 e2e）：渲染 ToolCallError 不应抛 AttributeError"""
    from io import StringIO
    from rich.console import Console
    from arh.ui.renderer import StreamRenderer
    from arh.core.stream_events import ToolCallError

    console = Console(file=StringIO(), force_terminal=False, width=120)
    renderer = StreamRenderer(console=console)
    # 不应抛异常
    await renderer.render(ToolCallError(
        tool_call_id="abc", tool_name="read_file",
        error="文件不存在: foo.md", error_category="not_found",
    ))


@pytest.mark.asyncio
async def test_skill_extractor_warnings_demoted():
    """回归 #3：SkillExtractor frontmatter 校验失败应是 debug 不是 warning，
    否则会污染前台 CLI（控制台 handler 默认 WARNING+）"""
    import inspect
    import arh.runtime.skill_extractor as se

    src = inspect.getsource(se)
    # 这三条原来都是 warning，应改成 debug
    assert "logger.warning(\"[SkillExtractor] frontmatter format invalid\")" not in src
    assert "logger.warning(\"[SkillExtractor] frontmatter missing name\")" not in src
    # debug 版本必须存在
    assert "logger.debug(\"[SkillExtractor] frontmatter format invalid\")" in src
    assert "logger.debug(\"[SkillExtractor] frontmatter missing name\")" in src


@pytest.mark.asyncio
async def test_render_warning_no_traceback_to_console():
    """回归 #2：render_stream_event 的 warning 不应使用 exc_info=True
    （否则 traceback 会被 stderr handler 打到用户屏幕）"""
    import inspect
    from arh.gateway.cli import adapter as ad

    src = inspect.getsource(ad.CLIAdapter.render_stream_event)
    # warning 调用不应包含 exc_info=True
    # 简单字符串检查：warning 行后面紧跟的不该有 exc_info=True
    assert "logger.warning" in src
    # 严格断言：traceback 用 debug 输出
    assert "logger.debug" in src and "exc_info=True" in src
    # 但 warning 行本身不带 exc_info
    warning_lines = [
        line for line in src.split("\n")
        if "logger.warning" in line and "exc_info" in line
    ]
    assert not warning_lines, (
        f"render_stream_event 中 logger.warning 不应使用 exc_info: {warning_lines}"
    )


@pytest.mark.asyncio
async def test_streamstart_does_not_render_user_panel():
    """回归 #1（v2）：StreamStart 不再画 User Panel
    （prompt_toolkit 已经 echo 用户输入，再画一次会重复显示）"""
    from io import StringIO
    from rich.console import Console
    from arh.ui.renderer import StreamRenderer
    from arh.core.stream_events import StreamStart

    buf = StringIO()
    console = Console(file=buf, force_terminal=False, width=120, no_color=True)
    renderer = StreamRenderer(console=console)

    user_input = "测试输入内容请你别再画一遍"
    await renderer.render(StreamStart(
        session_id="s1", runtime_id="r1", user_query=user_input,
    ))
    output = buf.getvalue()
    # 用户输入不应再次出现在输出中
    assert user_input not in output, (
        f"StreamStart 不应回显用户输入到 Panel，实际：{output!r}"
    )
    # 也不应出现 User panel 标题
    assert "👤" not in output and "User" not in output


@pytest.mark.asyncio
async def test_empty_reply_renders_warning_panel():
    """回归 #2（v2）：LLM 返回空内容时应显式提示，不再画空 Panel"""
    from io import StringIO
    from rich.console import Console
    from arh.ui.renderer import StreamRenderer
    from arh.core.stream_events import TextComplete

    buf = StringIO()
    console = Console(file=buf, force_terminal=False, width=120, no_color=True)
    renderer = StreamRenderer(console=console)

    # 1) 完全空字符串
    await renderer.render(TextComplete(text="", is_final=True, format="markdown"))
    out1 = buf.getvalue()
    assert "空回复" in out1 or "空内容" in out1
    assert "max_tokens" in out1.lower() or "compress" in out1

    # 2) 只有空白
    buf2 = StringIO()
    console2 = Console(file=buf2, force_terminal=False, width=120, no_color=True)
    renderer2 = StreamRenderer(console=console2)
    await renderer2.render(TextComplete(text="   \n  ", is_final=True))
    out2 = buf2.getvalue()
    assert "空回复" in out2 or "空内容" in out2
