"""
集中式日志系统（参考 hermes-agent/hermes_logging.py 重构）

设计要点：
1. **多文件分离**（按用途）：
   - `arh.log`     INFO+，全量活动，主要排障文件
   - `errors.log`  WARNING+，仅错误/警告，快速 triage
   - `gateway.log` INFO+，仅 gateway.* 组件（mode="gateway" 时启用）
2. **RotatingFileHandler**：按大小切割（默认 5MB×3 备份），不会无限膨胀
3. **默认无控制台 handler**：避免 WARNING/ERROR 直接刷到用户 TUI；
   开启方式：`setup_verbose_logging()` 或环境变量 `ARH_CONSOLE_LOG=INFO`
4. **session_id 注入**：通过全局 `LogRecordFactory`，每条日志都带 `[session-id]`
   标签（无论 logger 名）。线程局部存储，跨 logger 共享。
5. **idempotent setup**：`_logging_initialized` 哨兵，重复调用安全
6. **第三方库降噪**：openai/httpx/asyncio/... 一律压到 WARNING

API 兼容：
- `setup_logger(level=...)`：旧入口，等价于 `setup_logging()`
- `get_logger(name)`：拿 logger 实例
- `setup_verbose_logging()`：手动开 console handler（仅 --verbose 用）
- `set_session_context(sid)` / `clear_session_context()`：会话上下文
"""

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional, Sequence


# ---------------------------------------------------------------------------
# 全局状态
# ---------------------------------------------------------------------------

# 哨兵：避免重复初始化（hermes 风格，幂等）
_logging_initialized = False

# 线程局部：每个对话的 session_id
_session_context = threading.local()


# 第三方库默认一律压到 WARNING
_NOISY_LOGGERS = (
    "uvicorn", "uvicorn.access", "uvicorn.error",
    "httpx", "httpcore", "httpcore.http11", "httpcore.connection",
    "openai", "openai._base_client",
    "anthropic",
    "urllib3", "urllib3.connectionpool",
    "asyncio",
    "apscheduler", "apscheduler.scheduler", "apscheduler.executors.default",
    "fastapi",
    "sqlalchemy.engine", "sqlalchemy",
    "websockets",
    "arxiv",
    "chardet", "charset_normalizer",
    "filelock",
    "markdown_it",
    "hpack", "hpack.hpack",
)


# 日志格式：包含时间戳、等级、可选 session 标签、logger 名、消息
_LOG_FORMAT = "%(asctime)s %(levelname)s%(session_tag)s %(name)s: %(message)s"
_LOG_FORMAT_VERBOSE = (
    "%(asctime)s - %(name)s - %(levelname)s%(session_tag)s - %(message)s"
)


# ---------------------------------------------------------------------------
# Session context（对外 API）
# ---------------------------------------------------------------------------

def set_session_context(session_id: str) -> None:
    """设置当前线程的 session_id，后续日志都会带 [session_id] 标签

    在 dispatch / run_conversation 开始时调用。
    """
    _session_context.session_id = session_id


def clear_session_context() -> None:
    """清除当前线程 session_id"""
    _session_context.session_id = None


def get_session_context() -> Optional[str]:
    return getattr(_session_context, "session_id", None)


# ---------------------------------------------------------------------------
# LogRecord factory：把 session_tag 注入到每条 record
# ---------------------------------------------------------------------------

def _install_session_record_factory() -> None:
    """全局替换 LogRecord factory，让 %(session_tag)s 永远可用

    比 logging.Filter 更彻底——记录创建时就有 session_tag 字段，
    第三方库的记录、未挂 filter 的 logger 都能拿到，避免 KeyError。
    幂等：通过 `_arh_session_injector` 标记防双重 wrap。
    """
    current_factory = logging.getLogRecordFactory()
    if getattr(current_factory, "_arh_session_injector", False):
        return  # already installed

    def _record_factory(*args, **kwargs):
        record = current_factory(*args, **kwargs)
        sid = getattr(_session_context, "session_id", None)
        # 短 ID 显示（取前 8 位），完整 id 太长会污染每行
        record.session_tag = f" [{sid[:8]}]" if sid else ""  # type: ignore
        return record

    _record_factory._arh_session_injector = True  # type: ignore
    logging.setLogRecordFactory(_record_factory)


# 模块加载时立即装好，确保第三方库的早期日志也能带 session_tag
_install_session_record_factory()


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------

class _ComponentFilter(logging.Filter):
    """只放行 logger 名以指定 prefix 开头的记录

    用于把 gateway 相关的日志单独路由到 gateway.log，
    同时不影响 arh.log 这个全量 catch-all。
    """

    def __init__(self, prefixes: Sequence[str]) -> None:
        super().__init__()
        self._prefixes = tuple(prefixes)

    def filter(self, record: logging.LogRecord) -> bool:
        return record.name.startswith(self._prefixes)


# 各组件 logger 名前缀
COMPONENT_PREFIXES = {
    "gateway": ("arh.gateway",),
    "agent":   ("arh.runtime", "arh.core.agent_loop", "arh.core.app"),
    "tools":   ("arh.tools",),
    "llm":     ("arh.llm",),
    "skills":  ("arh.skills",),
}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _add_rotating_handler(
    logger: logging.Logger,
    path: Path,
    *,
    level: int,
    max_bytes: int,
    backup_count: int,
    formatter: logging.Formatter,
    log_filter: Optional[logging.Filter] = None,
) -> Optional[RotatingFileHandler]:
    """挂一个 RotatingFileHandler 到 logger（按文件路径去重，幂等）"""
    resolved = path.resolve()
    for existing in logger.handlers:
        if (
            isinstance(existing, RotatingFileHandler)
            and Path(getattr(existing, "baseFilename", "")).resolve() == resolved
        ):
            return None  # already attached

    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        str(path), maxBytes=max_bytes, backupCount=backup_count,
        encoding="utf-8",
    )
    handler.setLevel(level)
    handler.setFormatter(formatter)
    if log_filter is not None:
        handler.addFilter(log_filter)
    logger.addHandler(handler)
    return handler


def _quiet_noisy_loggers(
    level: int = logging.WARNING,
    file_handler: Optional[logging.Handler] = None,
) -> None:
    """把第三方噪音库压到 WARNING"""
    for name in _NOISY_LOGGERS:
        lg = logging.getLogger(name)
        lg.setLevel(level)
        # 不强行 propagate=False —— 让他们的 WARNING+ 能到达 root 的文件 handler
        if file_handler is not None and file_handler not in lg.handlers:
            lg.addHandler(file_handler)


def _resolve_log_dir(log_dir: str = "") -> str:
    if log_dir:
        return log_dir
    try:
        from arh.core.paths import get_logs_dir
        return str(get_logs_dir())
    except Exception:
        return "logs"


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def setup_logging(
    *,
    log_dir: str = "",
    log_level: int = logging.INFO,
    max_size_mb: int = 5,
    backup_count: int = 3,
    mode: str = "cli",
    force: bool = False,
) -> Path:
    """配置 ARH 日志子系统（幂等）

    Parameters
    ----------
    log_dir       日志目录，默认 ARH_HOME/logs
    log_level     文件日志最低等级（默认 INFO）
    max_size_mb   单个日志文件最大体积（默认 5MB）
    backup_count  rotation 备份数（默认 3）
    mode          调用方上下文："cli" / "gateway" / "cron" / "test"
                  当 "gateway" 时额外创建 gateway.log（仅 gateway.* 组件）
    force         即使已初始化也重新跑

    Returns
    -------
    logs/ 目录路径
    """
    global _logging_initialized
    log_dir_path = Path(_resolve_log_dir(log_dir))
    if _logging_initialized and not force:
        return log_dir_path

    log_dir_path.mkdir(parents=True, exist_ok=True)
    max_bytes = max_size_mb * 1024 * 1024

    fmt = logging.Formatter(_LOG_FORMAT, datefmt="%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()

    # 根 logger 等级压到合适值，否则 handler 收不到
    if root.level == logging.NOTSET or root.level > log_level:
        root.setLevel(log_level)

    # --- arh.log（INFO+，主活动日志） ---
    main_handler = _add_rotating_handler(
        root, log_dir_path / "arh.log",
        level=log_level, max_bytes=max_bytes, backup_count=backup_count,
        formatter=fmt,
    )

    # --- errors.log（WARNING+，快速 triage） ---
    _add_rotating_handler(
        root, log_dir_path / "errors.log",
        level=logging.WARNING, max_bytes=2 * 1024 * 1024, backup_count=2,
        formatter=fmt,
    )

    # --- gateway.log（INFO+，仅 gateway 组件） ---
    if mode == "gateway":
        _add_rotating_handler(
            root, log_dir_path / "gateway.log",
            level=logging.INFO, max_bytes=max_bytes, backup_count=backup_count,
            formatter=fmt,
            log_filter=_ComponentFilter(COMPONENT_PREFIXES["gateway"]),
        )

    # --- 第三方库压噪 ---
    _quiet_noisy_loggers(level=logging.WARNING, file_handler=main_handler)

    # --- 环境变量触发的 console handler（开发者临时调试用） ---
    env_level = os.environ.get("ARH_CONSOLE_LOG", "").upper()
    if env_level:
        level_map = {
            "DEBUG": logging.DEBUG, "INFO": logging.INFO,
            "WARNING": logging.WARNING, "WARN": logging.WARNING,
            "ERROR": logging.ERROR, "CRITICAL": logging.CRITICAL,
        }
        if env_level in level_map:
            setup_verbose_logging(level=level_map[env_level])

    _logging_initialized = True
    return log_dir_path


def setup_verbose_logging(level: int = logging.DEBUG) -> None:
    """显式启用控制台日志（--verbose 模式 / 调试时）

    默认不挂控制台 handler，避免 WARNING/ERROR 直接刷到 TUI 屏幕。
    需要看实时日志时由用户主动调这个函数。
    """
    root = logging.getLogger()

    # 防重复挂载：检查标记
    for h in root.handlers:
        if isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler):
            if getattr(h, "_arh_verbose", False):
                return

    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(
        _LOG_FORMAT_VERBOSE, datefmt="%H:%M:%S",
    ))
    handler._arh_verbose = True  # type: ignore
    root.addHandler(handler)

    if root.level > level:
        root.setLevel(level)


# ---------------------------------------------------------------------------
# API 兼容：旧的 setup_logger / get_logger
# ---------------------------------------------------------------------------

def setup_logger(
    name: str = "arh",
    level: int = logging.INFO,
    log_dir: str = "",
    log_file: str = "arh.log",  # 已废弃：固定为 arh.log
    console_level: Optional[int] = None,  # 已废弃：用 setup_verbose_logging
) -> logging.Logger:
    """[兼容旧 API] 等价于 setup_logging() + 返回 'arh' logger

    新代码请直接调 `setup_logging(...)` + `get_logger(...)`。
    """
    setup_logging(log_dir=log_dir, log_level=level)

    # 兼容：console_level 显式指定时启用控制台
    if console_level is not None:
        setup_verbose_logging(level=console_level)

    logger = logging.getLogger(name)
    if logger.level == logging.NOTSET:
        logger.setLevel(level)
    return logger


def get_logger(name: str = "arh") -> logging.Logger:
    """拿 logger 实例（标准 logging API 透传）"""
    return logging.getLogger(name)


__all__ = [
    "setup_logging",
    "setup_logger",
    "setup_verbose_logging",
    "get_logger",
    "set_session_context",
    "clear_session_context",
    "get_session_context",
    "COMPONENT_PREFIXES",
]
