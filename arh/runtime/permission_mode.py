"""
PermissionMode — 权限模式（参考 Claude Code 的 4 种 mode）

4 种模式：
- default:       每次询问 write 工具，用户回答 y/a/n
- plan:          阻止一切 write 工具；LLM 必须先 exit_plan_mode 过审批才能干
- accept_edits:  write 工具自动通过（文件编辑不再询问），但 exec 仍会询问
- yolo:          一切 write 工具自动通过（用户对 trusted 工作区完全信任）

切换触发：
- 用户命令：/mode [default|plan|accept_edits|yolo]
- LLM 主动：调用 enter_plan_mode() / exit_plan_mode() 工具
- CLI 快捷键：Shift+Tab 循环（暂未实现）

Session 级持久化：每个 session_id 独立一份 PermissionMode，dispatch 间保持。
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
    """单个 session 的权限状态"""
    mode: PermissionMode = PermissionMode.DEFAULT
    # 进入 plan 模式前的上一个模式（退出 plan 时恢复）
    pre_plan_mode: Optional[PermissionMode] = None
    # plan 进入时间戳（20 分钟 TTL，参考旧 plan_mode）
    entered_plan_at: float = 0.0
    # LLM 申请进入 plan 时给的理由
    plan_reason: str = ""
    # 批准进入 execute 后 LLM 提交的 plan summary
    approved_plan_summary: str = ""
    approved_at: float = 0.0

    def is_plan(self) -> bool:
        return self.mode == PermissionMode.PLAN

    def is_writes_auto_approved(self) -> bool:
        """write 工具（file edit/write）是否免询问"""
        return self.mode in (PermissionMode.ACCEPT_EDITS, PermissionMode.YOLO)

    def is_exec_auto_approved(self) -> bool:
        """exec 工具是否免询问（只有 YOLO）"""
        return self.mode == PermissionMode.YOLO

    def can_call_write_tool(self) -> bool:
        """LLM 是否可以调写入类工具（plan 模式下一律不可）"""
        return self.mode != PermissionMode.PLAN


# session_id -> PermissionState
_SESSION_STATES: Dict[str, PermissionState] = {}

# 进入 plan 后 session 级保留时长（超过后自动回 default）
PLAN_TTL_SECONDS = 1200


def get_state(session_id: str) -> PermissionState:
    """获取或创建 session 的权限状态"""
    st = _SESSION_STATES.get(session_id)
    if st is None:
        st = PermissionState()
        _SESSION_STATES[session_id] = st
        return st

    # plan 模式 TTL 检查
    if st.mode == PermissionMode.PLAN and st.entered_plan_at > 0:
        if time.time() - st.entered_plan_at > PLAN_TTL_SECONDS:
            st.mode = st.pre_plan_mode or PermissionMode.DEFAULT
            st.pre_plan_mode = None
            st.entered_plan_at = 0.0
            st.plan_reason = ""
    return st


def set_mode(session_id: str, mode: PermissionMode, reason: str = "") -> PermissionState:
    """切换模式（用户 /mode 命令 或 LLM 调工具）"""
    st = get_state(session_id)
    if mode == PermissionMode.PLAN and st.mode != PermissionMode.PLAN:
        # 进入 plan：记录之前的 mode 用于退出时恢复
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
    """从 plan 模式退出并进入（或恢复到）执行态"""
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


# ---- contextvar 注入：agent_loop 通过 get_current_state() 读取 ----

_current_state: contextvars.ContextVar[Optional[PermissionState]] = \
    contextvars.ContextVar("arh_perm_state", default=None)


def init_for_dispatch(session_id: str):
    """dispatch 入口调一次：设置 contextvar

    返回 (state, token)；调用方在 finally 里 reset_state(token)。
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
    """中文描述（用于 UI 展示）"""
    return {
        PermissionMode.DEFAULT:      "默认（写入工具需逐条审批）",
        PermissionMode.PLAN:         "Plan（规划中，写入工具全部拦截）",
        PermissionMode.ACCEPT_EDITS: "Accept Edits（文件写入免询问，exec 仍需审批）",
        PermissionMode.YOLO:         "YOLO（全部工具免询问，慎用）",
    }.get(mode, mode.value)
