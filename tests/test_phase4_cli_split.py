"""Characterization tests for Phase 4: CLI commands module split.

Guards:
- arh/gateway/cli/commands.py 是独立 importable module
- register_all_commands(app, router, runtime) 公开接口存在
- ARHApp._register_gateway_commands 调用后 router 挂载预期数量命令
- app.py 大幅瘦身（不再塞 1500 行命令代码）
"""
from __future__ import annotations

import pytest


def test_commands_module_importable():
    """新模块 arh/gateway/cli/commands.py 可 import。"""
    from arh.gateway.cli import commands  # noqa: F401
    assert hasattr(commands, "register_all_commands"), (
        "register_all_commands 公开入口必须存在"
    )
    assert hasattr(commands, "_register_gateway_commands")
    assert hasattr(commands, "_register_hermes_style_commands")


def test_app_py_is_thin_now():
    """app.py 从 ~1919 行瘦身到 <600 行。"""
    from pathlib import Path
    app_path = Path(__file__).parent.parent / "arh" / "core" / "app.py"
    line_count = len(app_path.read_text().splitlines())
    assert line_count < 600, (
        f"app.py 期望 <600 行（Phase 4 拆分后），实际 {line_count} 行"
    )


def test_commands_module_has_expected_size():
    """commands.py 承接了原命令块，应 >1000 行。"""
    from pathlib import Path
    cmd_path = Path(__file__).parent.parent / "arh" / "gateway" / "cli" / "commands.py"
    line_count = len(cmd_path.read_text().splitlines())
    assert line_count > 1000, (
        f"commands.py 期望 >1000 行（承载原 app.py 命令块），实际 {line_count} 行"
    )


@pytest.mark.asyncio
async def test_register_all_commands_registers_all_builtins():
    """ARHApp init 后 router 上应挂载所有预期内置命令。"""
    from arh.core.app import ARHApp
    app = ARHApp(config_path="config.yaml")
    await app.init()
    try:
        handlers = app.gateway.router._command_handlers
        # 必须包含 Phase 1 前就有的所有关键命令
        expected = {
            "/resume", "/tasks", "/checkpoints",
            "/llm", "/mode", "/allow-rules",
            "/help", "/new", "/reset", "/retry", "/undo", "/stop",
            "/usage", "/insights", "/compress", "/personality",
            "/queue", "/steer", "/btw", "/skills", "/env", "/status", "/copy",
            "/clear", "/history", "/save", "/title", "/branch", "/fork",
            "/background", "/bg", "/agents", "/q", "/snap", "/snapshot",
            "/profile", "/platforms", "/gateway", "/debug",
            "/config", "/model", "/provider", "/verbose", "/yolo",
            "/tools", "/toolsets", "/cron", "/reload", "/plugins",
            "/exit",
        }
        missing = expected - set(handlers.keys())
        assert not missing, f"Phase 4 拆分后这些命令未注册: {missing}"
    finally:
        await app.stop()


@pytest.mark.asyncio
async def test_skill_commands_also_registered():
    """每个 skill 应注册为 /<skill-name> 命令（kebab-case）。"""
    from arh.core.app import ARHApp
    from arh.skills.loader import skill_loader

    app = ARHApp(config_path="config.yaml")
    await app.init()
    try:
        handlers = app.gateway.router._command_handlers
        for skill_name in skill_loader.list_skills():
            expected_cmd = "/" + skill_name.replace("_", "-")
            assert expected_cmd in handlers, (
                f"skill {skill_name!r} 未注册为 {expected_cmd!r}"
            )
    finally:
        await app.stop()


@pytest.mark.asyncio
async def test_aliases_work():
    """别名命令应与主命令映射到同一 handler。"""
    from arh.core.app import ARHApp
    app = ARHApp(config_path="config.yaml")
    await app.init()
    try:
        handlers = app.gateway.router._command_handlers
        alias_pairs = [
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
        for alias, target in alias_pairs:
            assert alias in handlers, f"alias {alias!r} 未注册"
            assert target in handlers, f"target {target!r} 未注册"
    finally:
        await app.stop()


@pytest.mark.asyncio
async def test_app_register_gateway_commands_is_idempotent_enough():
    """_register_gateway_commands 调 register_all_commands；
    再调一次不应 crash（handlers 会被覆盖重复注册，不抛异常）。"""
    from arh.core.app import ARHApp
    app = ARHApp(config_path="config.yaml")
    await app.init()
    try:
        initial_count = len(app.gateway.router._command_handlers)
        # 再跑一次
        app._register_gateway_commands()
        after_count = len(app.gateway.router._command_handlers)
        # 数量不应改变（覆盖注册）
        assert after_count == initial_count, (
            f"重复注册应幂等：initial={initial_count}, after={after_count}"
        )
    finally:
        await app.stop()


def test_no_stale_self_references_in_commands():
    """commands.py 不应残留 self.gateway / self.runtime 等类方法风格引用。"""
    from pathlib import Path
    cmd_path = Path(__file__).parent.parent / "arh" / "gateway" / "cli" / "commands.py"
    text = cmd_path.read_text()
    # 这些模式曾属于 ARHApp 方法闭包内部
    # Phase 4 转换后应全部改成 app.* 或 runtime（函数参数）
    bad_patterns = [
        "self.gateway",
        "self.runtime",
        "self._register_skill_commands_fn",
    ]
    for pat in bad_patterns:
        assert pat not in text, (
            f"commands.py 仍含遗留 {pat!r} —— Phase 4 转换不完整"
        )
