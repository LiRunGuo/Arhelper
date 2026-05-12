"""
Centralized logging system (refactored from hermes-agent/hermes_logging.py)

Design points:
1. **Multi-file separation** (by purpose):
   - `arh.log`     INFO+, full activity, main troubleshooting file
   - `errors.log`  WARNING+, errors/warnings only, quick triage
   - `gateway.log` INFO+, gateway.* components only (enabled when mode="gateway")
2. **RotatingFileHandler**: rotates by size (default 5MB x 3 backups), won't grow indefinitely
3. **No console handler by default**: prevents WARNING/ERROR from flooding user TUI;
   enable via: `setup_verbose_logging()` or environment variable `ARH_CONSOLE_LOG=INFO`
4. **session_id injection**: via global `LogRecordFactory`, every log line gets `[session-id]`
   tag (regardless of logger name). Thread-local storage, shared across loggers.
5. **Idempotent setup**: `_logging_initialized` sentinel, safe to call multiple times
6. **Third-party library noise reduction**: openai/httpx/asyncio/... all forced to WARNING

API compatibility:
- `setup_logger(level=...)`: old entry point, equivalent to `setup_logging()`
- `get_logger(name)`: get logger instance
- `setup_verbose_logging()`: manually enable console handler (--verbose only)
- `set_session_context(sid)` / `clear_session_context()`: session context
"""

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional, Sequence


# ---------------------------------------------------------------------------
# Global state
# ---------------------------------------------------------------------------

# Sentinel: prevent duplicate initialization (hermes style, idempotent)
_logging_initialized = False

# Thread-local: session_id for each conversation
_session_context = threading.local()


# Third-party libraries default to WARNING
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


# Log format: includes timestamp, level, optional session tag, logger name, message
_LOG_FORMAT = "%(asctime)s %(levelname)s%(session_tag)s %(name)s: %(message)s"
_LOG_FORMAT_VERBOSE = (
    "%(asctime)s - %(name)s - %(levelname)s%(session_tag)s - %(message)s"
)


# ---------------------------------------------------------------------------
# Session context (public API)
# ---------------------------------------------------------------------------

def set_session_context(session_id: str) -> None:
    """Set current thread's session_id, subsequent logs will have [session_id] tag

    Called at the start of dispatch / run_conversation.
    """
    _session_context.session_id = session_id


def clear_session_context() -> None:
    """Clear current thread session_id"""
    _session_context.session_id = None


def get_session_context() -> Optional[str]:
    return getattr(_session_context, "session_id", None)


# ---------------------------------------------------------------------------
# LogRecord factory: inject session_tag into every record
# ---------------------------------------------------------------------------

def _install_session_record_factory() -> None:
    """Globally replace LogRecord factory so %(session_tag)s is always available

    More thorough than logging.Filter - records have session_tag field at creation,
    third-party library records and loggers without filters can access it, avoiding KeyError.
    Idempotent: uses `_arh_session_injector` flag to prevent double wrapping.
    """
    current_factory = logging.getLogRecordFactory()
    if getattr(current_factory, "_arh_session_injector", False):
        return  # already installed

    def _record_factory(*args, **kwargs):
        record = current_factory(*args, **kwargs)
        sid = getattr(_session_context, "session_id", None)
        # Short ID display (first 8 chars), full id too long would pollute every line
        record.session_tag = f" [{sid[:8]}]" if sid else ""  # type: ignore
        return record

    _record_factory._arh_session_injector = True  # type: ignore
    logging.setLogRecordFactory(_record_factory)


# Install immediately on module load to ensure early logs from third-party libraries also have session_tag
_install_session_record_factory()


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------

class _ComponentFilter(logging.Filter):
    """Only allow records whose logger name starts with specified prefix

    Used to route gateway-related logs to gateway.log separately,
    while not affecting arh.log which is the full catch-all.
    """

    def __init__(self, prefixes: Sequence[str]) -> None:
        super().__init__()
        self._prefixes = tuple(prefixes)

    def filter(self, record: logging.LogRecord) -> bool:
        return record.name.startswith(self._prefixes)


# Logger name prefixes for each component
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
    """Attach a RotatingFileHandler to logger (deduplicate by file path, idempotent)"""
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
    """Suppress third-party noisy libraries to WARNING"""
    for name in _NOISY_LOGGERS:
        lg = logging.getLogger(name)
        lg.setLevel(level)
        # Don't force propagate=False -- let their WARNING+ reach root's file handler
        if file_handler is not None and file_handler not in lg.handlers:
            lg.addHandler(file_handler)


def _resolve_log_dir(log_dir: str = "") -> str:
    """Resolve log directory path"""
    if log_dir:
        return log_dir
    try:
        from arh.core.paths import get_logs_dir
        return str(get_logs_dir())
    except Exception:
        return "logs"


# ---------------------------------------------------------------------------
# Main entry point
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
    """Configure ARH logging subsystem (idempotent)

    Parameters
    ----------
    log_dir       log directory, default ARH_HOME/logs
    log_level     minimum file log level (default INFO)
    max_size_mb   maximum single log file size (default 5MB)
    backup_count  rotation backup count (default 3)
    mode          caller context: "cli" / "gateway" / "cron" / "test"
                  when "gateway", additionally creates gateway.log (gateway.* components only)
    force         re-run even if already initialized

    Returns
    -------
    logs/ directory path
    """
    global _logging_initialized
    log_dir_path = Path(_resolve_log_dir(log_dir))
    if _logging_initialized and not force:
        return log_dir_path

    log_dir_path.mkdir(parents=True, exist_ok=True)
    max_bytes = max_size_mb * 1024 * 1024

    fmt = logging.Formatter(_LOG_FORMAT, datefmt="%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()

    # Set root logger level to appropriate value, otherwise handlers won't receive
    if root.level == logging.NOTSET or root.level > log_level:
        root.setLevel(log_level)

    # --- arh.log (INFO+, main activity log) ---
    main_handler = _add_rotating_handler(
        root, log_dir_path / "arh.log",
        level=log_level, max_bytes=max_bytes, backup_count=backup_count,
        formatter=fmt,
    )

    # --- errors.log (WARNING+, quick triage) ---
    _add_rotating_handler(
        root, log_dir_path / "errors.log",
        level=logging.WARNING, max_bytes=2 * 1024 * 1024, backup_count=2,
        formatter=fmt,
    )

    # --- gateway.log (INFO+, gateway components only) ---
    if mode == "gateway":
        _add_rotating_handler(
            root, log_dir_path / "gateway.log",
            level=logging.INFO, max_bytes=max_bytes, backup_count=backup_count,
            formatter=fmt,
            log_filter=_ComponentFilter(COMPONENT_PREFIXES["gateway"]),
        )

    # --- Third-party library noise suppression ---
    _quiet_noisy_loggers(level=logging.WARNING, file_handler=main_handler)

    # --- Environment variable triggered console handler (for developer debugging) ---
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
    """Explicitly enable console logging (--verbose mode / debugging)

    By default, no console handler is attached to avoid WARNING/ERROR flooding the TUI screen.
    Call this function when you need to see real-time logs.
    """
    root = logging.getLogger()

    # Prevent duplicate mounting: check flag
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
# API compatibility: old setup_logger / get_logger
# ---------------------------------------------------------------------------

def setup_logger(
    name: str = "arh",
    level: int = logging.INFO,
    log_dir: str = "",
    log_file: str = "arh.log",  # Deprecated: fixed to arh.log
    console_level: Optional[int] = None,  # Deprecated: use setup_verbose_logging
) -> logging.Logger:
    """[Compatibility old API] Equivalent to setup_logging() + return 'arh' logger

    New code should directly call `setup_logging(...)` + `get_logger(...)`.
    """
    setup_logging(log_dir=log_dir, log_level=level)

    # Compatibility: enable console when console_level explicitly specified
    if console_level is not None:
        setup_verbose_logging(level=console_level)

    logger = logging.getLogger(name)
    if logger.level == logging.NOTSET:
        logger.setLevel(level)
    return logger


def get_logger(name: str = "arh") -> logging.Logger:
    """Get logger instance (standard logging API passthrough)"""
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
