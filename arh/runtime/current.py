"""
当前 Runtime 上下文 — ContextVar 形式

让工具能够访问正在执行的 AgentRuntime（用于 spawn_subagent 等需要父 runtime 的操作）。

使用方式：
    # 在 AgentRuntime.execute 开头
    token = set_current_runtime(self)
    try:
        ...
    finally:
        reset_current_runtime(token)

    # 在工具中
    runtime = get_current_runtime()
    response = await runtime.spawn_subagent(...)
"""

import contextvars
from typing import Any, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from arh.runtime.agent_runtime import AgentRuntime
    from arh.gateway.session_store import SessionInfo


_current_runtime: contextvars.ContextVar[Optional["AgentRuntime"]] = \
    contextvars.ContextVar("arh_current_runtime", default=None)

_current_session: contextvars.ContextVar[Optional["SessionInfo"]] = \
    contextvars.ContextVar("arh_current_session", default=None)

# 本次 dispatch 中的文件操作记录（write_file/edit_file 工具会 append）
_file_ops: contextvars.ContextVar[Optional[List[dict]]] = \
    contextvars.ContextVar("arh_file_ops", default=None)


def _safe_reset(var, token) -> None:
    """安全 reset —— 跨 Context 时吞异常

    contextvars.Token 必须在它被 .set() 时的同一个 Context 里 reset，
    否则抛 ValueError。异步生成器在遇到异常被中断时，finally 可能在
    不同 Context 里执行，这时 reset 会失败。

    我们忽略该错误，降级到 `var.set(None)`（至少在当前 Context 清一下）。
    """
    try:
        var.reset(token)
    except (ValueError, LookupError, TypeError, AttributeError):
        try:
            var.set(None)
        except Exception:
            pass


def set_current_runtime(runtime: "AgentRuntime"):
    """设置当前 runtime，返回 token 用于重置"""
    return _current_runtime.set(runtime)


def reset_current_runtime(token) -> None:
    """重置 runtime"""
    _safe_reset(_current_runtime, token)


def get_current_runtime() -> Optional["AgentRuntime"]:
    """获取当前 runtime（可能为 None）"""
    return _current_runtime.get()


def set_current_session(session: "SessionInfo"):
    """设置当前 session，返回 token"""
    return _current_session.set(session)


def reset_current_session(token) -> None:
    """重置 session"""
    _safe_reset(_current_session, token)


def get_current_session() -> Optional["SessionInfo"]:
    """获取当前 session"""
    return _current_session.get()


# ---- 文件操作记录 ----

def init_file_ops():
    """开始一个新的 dispatch，重置 file_ops；返回 token 用于 reset"""
    return _file_ops.set([])


def reset_file_ops(token):
    _safe_reset(_file_ops, token)


def record_file_op(op: str, path: str, **extra) -> None:
    """记录一次文件操作（write_file/edit_file 调用此方法）"""
    ops = _file_ops.get()
    if ops is None:
        return
    ops.append({"op": op, "path": path, **extra})


def get_file_ops() -> List[dict]:
    """获取本次 dispatch 中的所有文件操作"""
    ops = _file_ops.get()
    return list(ops) if ops else []
