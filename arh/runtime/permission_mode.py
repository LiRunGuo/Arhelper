"""
PermissionMode — 权限mode (reference Claude Code 's 4 种 mode）

4 种mode：
- default:       每次询问 write tool，用户回答 y/a/n
- plan:          阻止一切 write tool；LLM required先 exit_plan_mode ed审批才能干
- accept_edits:  write tool自动通ed（file编辑not再询问），但 exec 仍会询问
- yolo:          一切 write tool自动通ed（用户对 trusted 工作区完全信任）

切换触发：
- 用户command：/mode [default|plan|accept_edits|yolo]
- LLM 主动：call enter_plan_mode() / exit_plan_mode() tool
- CLI 快捷key：Shift+Tab loop（暂未实现）

Session 级持久化：每个 session_id isolated一份 PermissionMode，dispatch 间保持。
"""

from __future__ import annotations

import contextvars
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Optional


class PermissionMode(str, Enum):
    DEFAULT = "default"
    PLAN = "plan"
    ACCEPT_EDITS = "accept_edits"
    YOLO = "yolo"


@dataclass
class PermissionState:
    """单个 session 's权限status"""
    mode: PermissionMode = PermissionMode.DEFAULT
    # 进入 plan mode前's上一个mode（退出 plan 时resume）
    pre_plan_mode: Optional[PermissionMode] = None
    # plan 进入time戳（20 分钟 TTL，参考旧 plan_mode）
    entered_plan_at: float = 0.0
    # LLM 申请进入 plan 时给's理由
    plan_reason: str = ""
    # 批准进入 execute 后 LLM 提交's plan summary
    approved_plan_summary: str = ""
    approved_at: float = 0.0

    def is_plan(self) -> bool:
        return self.mode == PermissionMode.PLAN

    def is_writes_auto_approved(self) -> bool:
        """write tool（file edit/write）isnot免询问"""
        return self.mode in (PermissionMode.ACCEPT_EDITS, PermissionMode.YOLO)

    def is_exec_auto_approved(self) -> bool:
        """exec toolisnot免询问（只有 YOLO）"""
        return self.mode == PermissionMode.YOLO

    def can_call_write_tool(self) -> bool:
        """LLM isnot可以调writeclasstool（plan mode下一律not可）"""
        return self.mode != PermissionMode.PLAN


# session_id -> PermissionState
_SESSION_STATES: Dict[str, PermissionState] = {}

# 进入 plan 后 session 级保留时长（超ed后自动回 default）
PLAN_TTL_SECONDS = 1200


def get_state(session_id: str) -> PermissionState:
    """getorcreate session 's权限status"""
    st = _SESSION_STATES.get(session_id)
    if st is None:
        st = PermissionState()
        _SESSION_STATES[session_id] = st
        return st

    # plan mode TTL check
    if st.mode == PermissionMode.PLAN and st.entered_plan_at > 0:
        if time.time() - st.entered_plan_at > PLAN_TTL_SECONDS:
            st.mode = st.pre_plan_mode or PermissionMode.DEFAULT
            st.pre_plan_mode = None
            st.entered_plan_at = 0.0
            st.plan_reason = ""
    return st


def set_mode(session_id: str, mode: PermissionMode, reason: str = "") -> PermissionState:
    """切换mode（用户 /mode command or LLM 调tool）"""
    st = get_state(session_id)
    if mode == PermissionMode.PLAN and st.mode != PermissionMode.PLAN:
        # 进入 plan：记录之前's mode 用于退出时resume
        st.pre_plan_mode = st.mode
        st.entered_plan_at = time.time()
        st.plan_reason = reason
    elif st.mode == PermissionMode.PLAN and mode != PermissionMode.PLAN:
        # 退出 plan
        st.pre_plan_mode = None
        st.entered_plan_at = 0.0
        st.plan_reason = ""
    st.mode = mode
    return st


def enter_plan(session_id: str, reason: str = "") -> PermissionState:
    return set_mode(session_id, PermissionMode.PLAN, reason=reason)


def exit_plan_with_approval(session_id: str, summary: str) -> PermissionState:
    """from plan mode退出并进入（orresumeto）execute态"""
    st = get_state(session_id)
    if st.mode != PermissionMode.PLAN:
        return st
    prev = st.pre_plan_mode or PermissionMode.DEFAULT
    st.mode = prev
    st.pre_plan_mode = None
    st.entered_plan_at = 0.0
    st.plan_reason = ""
    st.approved_plan_summary = summary
    st.approved_at = time.time()
    return st


def clear_session(session_id: str) -> None:
    _SESSION_STATES.pop(session_id, None)


# ---- contextvar 注入：agent_loop 通ed get_current_state() read ----

_current_state: contextvars.ContextVar[Optional[PermissionState]] = \
    contextvars.ContextVar("arh_perm_state", default=None)


def init_for_dispatch(session_id: str):
    """dispatch 入口调一次：set contextvar

    return (state, token)；call方in finally 里 reset_state(token)。
    """
    state = get_state(session_id)
    token = _current_state.set(state)
    return state, token


def reset_state(token) -> None:
    try:
        _current_state.reset(token)
    except (ValueError, LookupError, TypeError, AttributeError):
        try:
            _current_state.set(None)
        except Exception:
            pass


def get_current_state() -> Optional[PermissionState]:
    return _current_state.get()


def describe(mode: PermissionMode) -> str:
    """中文description（用于 UI 展示）"""
    return {
        PermissionMode.DEFAULT:      "默认（writetool需逐条审批）",
        PermissionMode.PLAN:         "Plan（规划中，writetool全部拦截）",
        PermissionMode.ACCEPT_EDITS: "Accept Edits（filewrite免询问，exec 仍需审批）",
        PermissionMode.YOLO:         "YOLO（全部tool免询问，慎用）",
    }.get(mode, mode.value)
