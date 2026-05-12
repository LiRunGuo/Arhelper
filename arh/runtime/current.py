"""
when前 Runtime 上下文 — ContextVar 形式

让tool能够访问正inexecute's AgentRuntime（用于 spawn_subagent 等需要父 runtime 's操作）。

使用方式：
    # in AgentRuntime.execute 开头
    token = set_current_runtime(self)
    try:
        ...
    finally:
        reset_current_runtime(token)

    # intool中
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

# 本次 dispatch 中'sfile操作记录（write_file/edit_file tool会 append）
_file_ops: contextvars.ContextVar[Optional[List[dict]]] = \
    contextvars.ContextVar("arh_file_ops", default=None)


def _safe_reset(var, token) -> None:
    """安全 reset —— 跨 Context 时吞exception

    contextvars.Token requiredin它被 .set() 时's同一个 Context 里 reset，
    not则抛 ValueError。asyncgenerate器in遇toexception被interrupt时，finally 可能in
    not同 Context 里execute，这时 reset 会failed。

    我们ignore该error，降级to `var.set(None)`（至少inwhen前 Context 清一下）。
    """
    try:
        var.reset(token)
    except (ValueError, LookupError, TypeError, AttributeError):
        try:
            var.set(None)
        except Exception:
            pass


def set_current_runtime(runtime: "AgentRuntime"):
    """setwhen前 runtime，return token 用于重置"""
    return _current_runtime.set(runtime)


def reset_current_runtime(token) -> None:
    """重置 runtime"""
    _safe_reset(_current_runtime, token)


def get_current_runtime() -> Optional["AgentRuntime"]:
    """getwhen前 runtime（可能为 None）"""
    return _current_runtime.get()


def set_current_session(session: "SessionInfo"):
    """setwhen前 session，return token"""
    return _current_session.set(session)


def reset_current_session(token) -> None:
    """重置 session"""
    _safe_reset(_current_session, token)


def get_current_session() -> Optional["SessionInfo"]:
    """getwhen前 session"""
    return _current_session.get()


# ---- file操作记录 ----

def init_file_ops():
    """start一个新's dispatch，重置 file_ops；return token 用于 reset"""
    return _file_ops.set([])


def reset_file_ops(token):
    _safe_reset(_file_ops, token)


def record_file_op(op: str, path: str, **extra) -> None:
    """记录一次file操作（write_file/edit_file call此method）"""
    ops = _file_ops.get()
    if ops is None:
        return
    ops.append({"op": op, "path": path, **extra})


def get_file_ops() -> List[dict]:
    """get本次 dispatch 中's所有file操作"""
    ops = _file_ops.get()
    return list(ops) if ops else []
