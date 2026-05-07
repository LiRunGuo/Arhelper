"""日志系统测试 —— 验证 hermes 风格重构

覆盖：
- 多文件分离（arh.log + errors.log）
- RotatingFileHandler 已挂
- 默认无 console handler（不污染 TUI）
- session_tag 注入
- setup_verbose_logging 可手动开 console
- 第三方库被压噪到 WARNING
"""
import logging
import os
import shutil
import tempfile
from pathlib import Path
from logging.handlers import RotatingFileHandler

import pytest


@pytest.fixture
def fresh_logging():
    """每个测试用全新的 root handlers"""
    # 备份并清空
    root = logging.getLogger()
    saved = list(root.handlers)
    saved_level = root.level
    for h in list(root.handlers):
        root.removeHandler(h)

    # 重置 sentinel
    import arh.core.logger as al
    saved_init = al._logging_initialized
    al._logging_initialized = False

    tmpdir = Path(tempfile.mkdtemp(prefix="arh-log-test-"))
    yield tmpdir

    # 恢复
    for h in list(root.handlers):
        root.removeHandler(h)
    for h in saved:
        root.addHandler(h)
    root.setLevel(saved_level)
    al._logging_initialized = saved_init
    shutil.rmtree(tmpdir, ignore_errors=True)


def test_setup_logging_creates_two_files(fresh_logging):
    """arh.log 和 errors.log 都应被创建"""
    from arh.core.logger import setup_logging
    log_dir = setup_logging(log_dir=str(fresh_logging), force=True)
    assert (log_dir / "arh.log").exists()
    assert (log_dir / "errors.log").exists()


def test_setup_logging_uses_rotating_handler(fresh_logging):
    """主 handler 必须是 RotatingFileHandler（不是普通 FileHandler）"""
    from arh.core.logger import setup_logging
    setup_logging(log_dir=str(fresh_logging), force=True)
    root = logging.getLogger()
    rotating = [h for h in root.handlers if isinstance(h, RotatingFileHandler)]
    assert len(rotating) >= 2, f"应至少有 2 个 RotatingFileHandler（arh.log + errors.log），实际: {rotating}"


def test_setup_logging_no_console_handler_by_default(fresh_logging):
    """默认不应挂任何 stderr/stdout 的 StreamHandler（避免污染 TUI）

    pytest 自带 LogCaptureHandler 也是 StreamHandler 子类，故需排除。
    """
    from arh.core.logger import setup_logging
    # 确保环境变量没设
    os.environ.pop("ARH_CONSOLE_LOG", None)
    setup_logging(log_dir=str(fresh_logging), force=True)
    root = logging.getLogger()
    stream_handlers = [
        h for h in root.handlers
        if isinstance(h, logging.StreamHandler)
        and not isinstance(h, RotatingFileHandler)
        # 只看 stream 真的指向 stderr/stdout 的（pytest LogCapture 不算）
        and getattr(h, "stream", None) in (
            __import__("sys").stderr, __import__("sys").stdout,
        )
    ]
    assert not stream_handlers, f"默认不应有 console handler，实际: {stream_handlers}"


def test_setup_verbose_logging_adds_stream_handler(fresh_logging):
    """setup_verbose_logging() 应额外挂一个 stream handler"""
    from arh.core.logger import setup_logging, setup_verbose_logging
    setup_logging(log_dir=str(fresh_logging), force=True)
    setup_verbose_logging(level=logging.DEBUG)
    root = logging.getLogger()
    verbose_handlers = [
        h for h in root.handlers
        if getattr(h, "_arh_verbose", False)
    ]
    assert len(verbose_handlers) == 1


def test_setup_verbose_idempotent(fresh_logging):
    """重复调用 setup_verbose_logging 不应重复挂 handler"""
    from arh.core.logger import setup_logging, setup_verbose_logging
    setup_logging(log_dir=str(fresh_logging), force=True)
    setup_verbose_logging()
    setup_verbose_logging()
    setup_verbose_logging()
    root = logging.getLogger()
    verbose = [h for h in root.handlers if getattr(h, "_arh_verbose", False)]
    assert len(verbose) == 1


def test_session_context_injected(fresh_logging):
    """set_session_context 后日志应带 [sid] 标签"""
    from arh.core.logger import (
        setup_logging, set_session_context, clear_session_context, get_logger,
    )
    setup_logging(log_dir=str(fresh_logging), force=True)
    set_session_context("abc12345-xyz")

    log = get_logger("arh.test")
    log.info("hello world")

    # flush
    for h in logging.getLogger().handlers:
        h.flush()

    content = (fresh_logging / "arh.log").read_text()
    assert "[abc12345]" in content, f"日志应带 session_tag，实际内容：\n{content}"
    assert "hello world" in content

    clear_session_context()
    log.info("after clear")
    for h in logging.getLogger().handlers:
        h.flush()
    content2 = (fresh_logging / "arh.log").read_text()
    # 后一行不应有 session_tag
    after_lines = [ln for ln in content2.splitlines() if "after clear" in ln]
    assert after_lines
    assert "[abc12345]" not in after_lines[-1]


def test_errors_log_only_warnings_and_above(fresh_logging):
    """errors.log 只记 WARNING+，INFO 不应出现"""
    from arh.core.logger import setup_logging, get_logger
    setup_logging(log_dir=str(fresh_logging), force=True)
    log = get_logger("arh.test")
    log.info("info-message-not-in-errors")
    log.warning("warning-message-must-be-in-errors")
    for h in logging.getLogger().handlers:
        h.flush()

    err_content = (fresh_logging / "errors.log").read_text()
    assert "info-message-not-in-errors" not in err_content
    assert "warning-message-must-be-in-errors" in err_content


def test_setup_logging_idempotent(fresh_logging):
    """重复 setup 不应叠加 handler"""
    from arh.core.logger import setup_logging
    setup_logging(log_dir=str(fresh_logging), force=True)
    n1 = len(logging.getLogger().handlers)
    setup_logging(log_dir=str(fresh_logging))  # 不带 force
    n2 = len(logging.getLogger().handlers)
    assert n1 == n2, f"幂等性破坏：{n1} → {n2}"


def test_third_party_loggers_quieted(fresh_logging):
    """openai/httpx 等被压到 WARNING"""
    from arh.core.logger import setup_logging
    setup_logging(log_dir=str(fresh_logging), force=True)
    for name in ("openai", "httpx", "httpcore", "asyncio"):
        lg = logging.getLogger(name)
        assert lg.level >= logging.WARNING, f"{name} level={lg.level}"


def test_setup_logger_legacy_api_still_works(fresh_logging):
    """旧 setup_logger() 入口仍能用"""
    from arh.core.logger import setup_logger
    log = setup_logger(name="arh", level=logging.INFO, log_dir=str(fresh_logging))
    log.info("legacy api works")
    for h in logging.getLogger().handlers:
        h.flush()
    content = (fresh_logging / "arh.log").read_text()
    assert "legacy api works" in content


def test_console_log_env_var_triggers_verbose(fresh_logging, monkeypatch):
    """ARH_CONSOLE_LOG=INFO 应自动启用 verbose"""
    from arh.core.logger import setup_logging
    monkeypatch.setenv("ARH_CONSOLE_LOG", "INFO")
    setup_logging(log_dir=str(fresh_logging), force=True)
    root = logging.getLogger()
    verbose = [h for h in root.handlers if getattr(h, "_arh_verbose", False)]
    assert len(verbose) == 1
