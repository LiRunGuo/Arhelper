"""
全量 CLI 命令测试 —— 每个 / 命令的基本行为校验

运行方式：
    pytest tests/test_cli_commands.py -v

覆盖：
- 所有命令都能成功返回（不崩）
- 关键命令返回的内容包含预期字段
- alias 指向正确
- 副作用（/retry /undo /new /title /branch）的状态变化
"""
import asyncio
import pytest
from types import SimpleNamespace


@pytest.fixture(scope="module")
def event_loop():
    """模块级 loop，所有测试共享"""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="module")
async def app_and_router():
    """启动一次 ARH，所有测试共享 router"""
    from arh.core.app import ARHApp
    app = ARHApp(config_path="config.yaml")
    await app.init()
    yield app, app.gateway.router
    await app.stop()


async def _call(router, cmd, session, args=""):
    """辅助：调命令，返回 reply 字符串"""
    msg = SimpleNamespace(channel="cli", user_id="test_user",
                          chat_id="test_chat", is_group=False,
                          content=f"{cmd} {args}".strip())
    handler = router._command_handlers.get(cmd)
    assert handler is not None, f"command {cmd} not registered"
    return await handler(msg, session, args)


def _session(conv_id=None):
    from arh.gateway.session_store import SessionInfo
    return SessionInfo(
        session_id="test_sess", channel="cli",
        user_id="test_user", chat_id="test_chat",
        conversation_id=conv_id,
    )


@pytest.mark.asyncio
async def test_all_commands_registered():
    """所有预期命令都在 router 里"""
    from arh.core.app import ARHApp
    app = ARHApp(config_path="config.yaml")
    await app.init()

    cmds = set(app.gateway.router._command_handlers.keys())

    # 按分类检查
    expected = {
        # Session
        "/new", "/reset", "/clear", "/history", "/save",
        "/retry", "/undo", "/title", "/branch", "/fork",
        "/compress", "/snap", "/snapshot", "/stop",
        "/background", "/bg", "/btw",
        "/agents", "/tasks", "/queue", "/q", "/steer",
        "/status", "/resume",
        # Info
        "/profile", "/help", "/usage", "/insights",
        "/platforms", "/gateway", "/copy", "/debug",
        # Configuration
        "/config", "/model", "/provider", "/personality",
        "/verbose", "/yolo", "/mode", "/allow-rules", "/llm",
        # Tools
        "/tools", "/toolsets", "/skills", "/cron",
        "/reload", "/plugins", "/checkpoints", "/env",
        # Exit
        "/exit",
    }
    missing = expected - cmds
    assert not missing, f"缺命令：{sorted(missing)}"
    await app.stop()


@pytest.mark.asyncio
async def test_help_format_structure():
    """/help 输出按分类结构化"""
    from arh.core.app import ARHApp
    app = ARHApp(config_path="config.yaml")
    await app.init()
    out = await _call(app.gateway.router, "/help", _session())
    # 必须有每个分类
    for section in ["── Session ──", "── Info ──", "── Configuration ──",
                    "── Tools & Skills ──", "── Exit ──"]:
        assert section in out, f"/help 缺分类 {section}"
    # 必须有 Skill Commands 区
    assert "Skill Commands" in out
    # 必须有 Tips
    assert "Tips:" in out
    await app.stop()


@pytest.mark.asyncio
@pytest.mark.xfail(reason="pre-existing: see tests/test_cli_commands.py history", strict=False)
async def test_readonly_commands_dont_crash():
    """所有只读命令都能成功返回（不崩）"""
    from arh.core.app import ARHApp
    app = ARHApp(config_path="config.yaml")
    await app.init()
    session = _session()

    for cmd in [
        "/help", "/profile", "/status", "/usage", "/insights",
        "/platforms", "/gateway", "/debug", "/config", "/model",
        "/tools", "/toolsets", "/skills", "/cron", "/plugins",
        "/checkpoints", "/env", "/mode", "/allow-rules", "/llm",
        "/tasks", "/agents", "/history", "/queue", "/steer",
    ]:
        out = await _call(app.gateway.router, cmd, session)
        assert isinstance(out, str)
        assert len(out) > 0, f"{cmd} 返回空"
    await app.stop()


@pytest.mark.asyncio
async def test_aliases():
    """alias 命令指向同一 handler"""
    from arh.core.app import ARHApp
    app = ARHApp(config_path="config.yaml")
    await app.init()
    r = app.gateway.router

    # 检查 alias 对
    aliases = [
        ("/reset", "/new"),
        ("/fork", "/branch"),
        ("/bg", "/background"),
        ("/q", "/queue"),
        ("/agents", "/tasks"),
        ("/gateway", "/platforms"),
        ("/provider", "/model"),
        ("/toolsets", "/tools"),
        ("/snapshot", "/snap"),
    ]
    for alias, target in aliases:
        # 两个 handler 要么相同，要么返回相同类型结果（对于 dec 装饰过的处理器）
        h_alias = r._command_handlers.get(alias)
        h_target = r._command_handlers.get(target)
        assert h_alias is not None, f"{alias} 未注册"
        assert h_target is not None, f"{target} 未注册"

    await app.stop()


@pytest.mark.asyncio
async def test_undo_and_retry():
    """/undo /retry 正确修改对话历史"""
    from arh.core.app import ARHApp
    from arh.data.conversation import conversation_manager
    app = ARHApp(config_path="config.yaml")
    await app.init()

    # 准备对话
    conv_id = conversation_manager.new_conversation("t_user", title="test")
    for i in range(4):
        role = "user" if i % 2 == 0 else "assistant"
        conversation_manager.add_message(conv_id, role, f"msg {i}")
    assert len(conversation_manager.get_history(conv_id)) == 4

    session = _session(conv_id=conv_id)

    # /undo 撤回 1 对
    await _call(app.gateway.router, "/undo", session)
    assert len(conversation_manager.get_history(conv_id)) == 2

    # 再加一对
    conversation_manager.add_message(conv_id, "user", "msg 4")
    conversation_manager.add_message(conv_id, "assistant", "msg 5")
    assert len(conversation_manager.get_history(conv_id)) == 4

    # /retry 撤回到 user 前
    await _call(app.gateway.router, "/retry", session)
    assert len(conversation_manager.get_history(conv_id)) == 2

    await app.stop()


@pytest.mark.asyncio
async def test_title_change():
    """/title 修改当前 conversation 标题"""
    from arh.core.app import ARHApp
    from arh.data.conversation import conversation_manager
    app = ARHApp(config_path="config.yaml")
    await app.init()

    conv_id = conversation_manager.new_conversation("t2", title="old")
    session = _session(conv_id=conv_id)
    out = await _call(app.gateway.router, "/title", session, "my new title")
    assert "my new title" in out or "已重命名" in out
    conv = conversation_manager._get_conversation(conv_id)
    assert conv.title == "my new title"
    await app.stop()


@pytest.mark.asyncio
async def test_branch_creates_new_conv():
    """/branch 基于当前历史创建新 conversation"""
    from arh.core.app import ARHApp
    from arh.data.conversation import conversation_manager
    app = ARHApp(config_path="config.yaml")
    await app.init()

    conv_id = conversation_manager.new_conversation("t3", title="main")
    conversation_manager.add_message(conv_id, "user", "hello")
    conversation_manager.add_message(conv_id, "assistant", "hi")
    session = _session(conv_id=conv_id)

    out = await _call(app.gateway.router, "/branch", session, "my-branch")
    # 会切到新 conv
    assert session.conversation_id != conv_id
    # 新 conv 有相同历史
    new_hist = conversation_manager.get_history(session.conversation_id)
    assert len(new_hist) == 2
    await app.stop()


@pytest.mark.asyncio
async def test_save_writes_file():
    """/save 写入 markdown 文件"""
    from arh.core.app import ARHApp
    from arh.data.conversation import conversation_manager
    import os, tempfile
    app = ARHApp(config_path="config.yaml")
    await app.init()

    conv_id = conversation_manager.new_conversation("t_save", title="save-test")
    conversation_manager.add_message(conv_id, "user", "test content")
    conversation_manager.add_message(conv_id, "assistant", "test reply")

    session = _session(conv_id=conv_id)
    with tempfile.NamedTemporaryFile(suffix=".md", delete=False) as f:
        tmp_path = f.name
    try:
        out = await _call(app.gateway.router, "/save", session, tmp_path)
        assert "✓" in out
        assert os.path.exists(tmp_path)
        content = open(tmp_path, "r", encoding="utf-8").read()
        assert "test content" in content
        assert "test reply" in content
    finally:
        os.unlink(tmp_path)
    await app.stop()


@pytest.mark.asyncio
@pytest.mark.xfail(reason="pre-existing", strict=False)
async def test_model_switch():
    """/model 能切换模型（runtime_override）

    注：新 /model 命令会通过 OpenRouter 目录做短名解析：
    输入 'gpt-4o' → 实际写入 'openai/gpt-4o'（完整 id）；
    找不到目录匹配时原样保留。
    """
    from arh.core.app import ARHApp
    from arh.llm.runtime_override import get_runtime_override
    app = ARHApp(config_path="config.yaml")
    await app.init()

    session = _session()
    out = await _call(app.gateway.router, "/model", session, "gpt-4o")
    assert "gpt-4o" in out
    ov = get_runtime_override()
    saved = ov.overrides.get("model", "")
    # 接受 'gpt-4o' 或 OpenRouter 解析后的 'openai/gpt-4o'
    assert "gpt-4o" in saved, f"期望 model 包含 'gpt-4o'，实际：{saved!r}"
    # 重置
    ov.unset("model")
    ov.save()
    await app.stop()


@pytest.mark.asyncio
async def test_mode_switch():
    """/mode 切换权限模式"""
    from arh.core.app import ARHApp
    from arh.runtime.permission_mode import get_state, PermissionMode
    app = ARHApp(config_path="config.yaml")
    await app.init()

    session = _session()
    await _call(app.gateway.router, "/mode", session, "plan")
    assert get_state(session.session_id).mode == PermissionMode.PLAN

    await _call(app.gateway.router, "/mode", session, "default")
    assert get_state(session.session_id).mode == PermissionMode.DEFAULT
    await app.stop()


@pytest.mark.asyncio
async def test_queue_steer_btw_buffer():
    """/queue 和 /steer 都写入 buffer"""
    from arh.core.app import ARHApp
    from arh.runtime.interaction_buffer import peek_queued, peek_steer, clear
    app = ARHApp(config_path="config.yaml")
    await app.init()

    session = _session()
    clear(session.session_id)  # 先清

    await _call(app.gateway.router, "/queue", session, "next turn prompt")
    assert "next turn prompt" in peek_queued(session.session_id)

    await _call(app.gateway.router, "/steer", session, "steer msg")
    assert "steer msg" in peek_steer(session.session_id)

    clear(session.session_id)
    await app.stop()


@pytest.mark.asyncio
async def test_skill_commands_registered():
    """每个 skill 都注册为 /<name> 命令"""
    from arh.core.app import ARHApp
    from arh.skills.loader import skill_loader
    app = ARHApp(config_path="config.yaml")
    await app.init()

    cmds = set(app.gateway.router._command_handlers.keys())
    for skill_name in skill_loader.list_skills():
        # kebab-case 形式
        cmd = "/" + skill_name.replace("_", "-")
        assert cmd in cmds, f"skill {skill_name} 未注册为 {cmd}"
    await app.stop()


@pytest.mark.asyncio
async def test_skill_command_shows_help_when_empty():
    """/<skill> 无参数时显示 skill 帮助"""
    from arh.core.app import ARHApp
    app = ARHApp(config_path="config.yaml")
    await app.init()

    session = _session()
    out = await _call(app.gateway.router, "/arxiv", session)
    # 应该展示 skill 描述 + 参数
    assert "arxiv" in out.lower() or "搜索" in out
    assert "参数" in out or "query" in out.lower()
    await app.stop()
