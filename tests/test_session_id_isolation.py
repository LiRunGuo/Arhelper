"""会话隔离回归测试

历史 bug：CLI 用固定 chat_id="cli_session" → session_id 永远是
'cli:cli_user:cli_session' → 跨次启动共享所有 task/对话/记忆
→ "幻觉式假完成"症状的核心架构性诱因
"""
import pytest


@pytest.mark.asyncio
async def test_cli_adapter_generates_unique_chat_id_per_init():
    """每次 init 应生成不同的 chat_id"""
    import os
    os.environ.pop("ARH_RESUME_SESSION", None)

    from arh.gateway.cli.adapter import CLIAdapter

    a = CLIAdapter(config={})
    await a.init()
    id1 = a._cli_chat_id

    b = CLIAdapter(config={})
    await b.init()
    id2 = b._cli_chat_id

    assert id1 != id2, f"两次 init 应生成不同 chat_id，但都是 {id1!r}"
    # 不再是旧的固定值
    assert id1 != "cli_session"
    assert id2 != "cli_session"


@pytest.mark.asyncio
async def test_cli_chat_id_format_timestamp_and_uuid():
    """chat_id 应是 'YYYYMMDD_HHMMSS_xxxxxx' 格式"""
    import os
    import re
    os.environ.pop("ARH_RESUME_SESSION", None)

    from arh.gateway.cli.adapter import CLIAdapter
    a = CLIAdapter(config={})
    await a.init()
    assert re.match(r"^\d{8}_\d{6}_[0-9a-f]{6}$", a._cli_chat_id), a._cli_chat_id


@pytest.mark.asyncio
async def test_resume_env_var_restores_session():
    """ARH_RESUME_SESSION env 应恢复指定 chat_id"""
    import os

    os.environ["ARH_RESUME_SESSION"] = "20240101_120000_abc123"
    try:
        from arh.gateway.cli.adapter import CLIAdapter
        a = CLIAdapter(config={})
        await a.init()
        assert a._cli_chat_id == "20240101_120000_abc123"
        assert a._cli_resumed is True
    finally:
        os.environ.pop("ARH_RESUME_SESSION", None)


@pytest.mark.asyncio
async def test_normalized_message_uses_dynamic_chat_id():
    """normalize_message 拿到的 chat_id 应是 init 生成的，不是写死 'cli_session'"""
    import os
    os.environ.pop("ARH_RESUME_SESSION", None)

    from arh.gateway.cli.adapter import CLIAdapter
    a = CLIAdapter(config={})
    await a.init()

    # 验证：源代码中两处 normalize_message 的 chat_id 都用 self._cli_chat_id
    from pathlib import Path
    _ROOT = Path(__file__).resolve().parent.parent

    src = (_ROOT / "arh" / "gateway" / "cli" / "adapter.py").read_text()
    # 不应再出现写死的 "chat_id": "cli_session"
    assert '"chat_id": "cli_session"' not in src
    # 应有 self._cli_chat_id 引用
    assert "self._cli_chat_id" in src


def test_cli_resume_arg_in_parser():
    """arh chat 应支持 --resume 参数"""
    from arh.cli_entry import build_parser
    parser = build_parser()
    args = parser.parse_args(["chat", "--resume", "20240101_120000_abc123"])
    assert args.resume == "20240101_120000_abc123"

    # short flag -r
    args = parser.parse_args(["chat", "-r", "abc"])
    assert args.resume == "abc"


def test_active_tasks_has_ttl_filter():
    """ActiveTasks 注入应有 24h TTL 过滤"""
    from pathlib import Path
    _ROOT = Path(__file__).resolve().parent.parent
    src = (_ROOT / "arh" / "runtime" / "agent_runtime.py").read_text()
    # 关键字段都得在
    assert "_ttl_seconds" in src or "24 * 3600" in src
    assert "stale_count" in src or "过期任务" in src


def test_welcome_uses_real_chat_id_not_datetime_now():
    """欢迎屏的 Session 标签必须用真实 chat_id，不能用 datetime.now()"""
    from pathlib import Path
    _ROOT = Path(__file__).resolve().parent.parent
    src = (_ROOT / "arh" / "gateway" / "cli" / "adapter.py").read_text()
    # 旧的伪 sess_id 写法应已删除
    assert "sess_id = f\"{datetime.now().strftime" not in src
    # 应改用 self._cli_chat_id
    assert "_cli_chat_id" in src
    assert "Session: {sess_label}" in src or "Session: {sess_id}" in src
