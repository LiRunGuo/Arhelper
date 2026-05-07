"""
PlanMode — Plan-Execution 硬绑定

参考 Claude Code 的 plan mode + ExitPlanMode 工具、
OpenClaw 的 ExitPlanModeTool。

设计：
- 每次 dispatch 默认进入 plan 模式（只读工具可用）
- 写入性工具（write_file/edit_file/exec/crawl 等）在 plan 模式下被拦截
- Agent 必须先调 task_manage(create) 列出计划，再调 exit_plan_mode 申请执行
- exit_plan_mode 走 ApprovalGate（CLI 弹审批），通过后才进入 execute 模式

修正 3：session 级持久化（同一 session 20 分钟内 approved 过就免重复问）
"""

import asyncio
import contextvars
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional


class PlanState(str, Enum):
    PLAN = "plan"
    EXECUTE = "execute"


@dataclass
class PlanModeGate:
    """每次 dispatch 创建一个，跟踪当前 plan 状态"""
    state: PlanState = PlanState.PLAN
    plan_summary: str = ""
    approved_at_turn: int = -1
    approval_history: List[str] = field(default_factory=list)

    def is_plan_mode(self) -> bool:
        return self.state == PlanState.PLAN

    def is_execute_mode(self) -> bool:
        return self.state == PlanState.EXECUTE

    def can_call_tool(self, requires_plan: bool) -> bool:
        if not requires_plan:
            return True
        return self.is_execute_mode()

    def approve_plan(self, summary: str, turn: int = -1) -> None:
        self.state = PlanState.EXECUTE
        self.plan_summary = summary
        self.approved_at_turn = turn
        self.approval_history.append(f"@turn{turn}: {summary[:100]}")


# ---- Session 级 Plan 状态（跨 dispatch 持久化） ----

# session_id -> (last_approved_ts, plan_summary)
_SESSION_APPROVED: Dict[str, tuple] = {}
SESSION_PLAN_TTL_SECONDS = 1200  # 20 分钟


def get_session_plan_status(session_id: str) -> Optional[str]:
    """若 session 最近已 approved 过 plan，返回 summary；否则返回 None"""
    entry = _SESSION_APPROVED.get(session_id)
    if entry is None:
        return None
    ts, summary = entry
    if time.time() - ts > SESSION_PLAN_TTL_SECONDS:
        _SESSION_APPROVED.pop(session_id, None)
        return None
    return summary


def mark_session_approved(session_id: str, summary: str) -> None:
    _SESSION_APPROVED[session_id] = (time.time(), summary)


def clear_session_plan(session_id: str) -> None:
    _SESSION_APPROVED.pop(session_id, None)


# 当前 dispatch 的 PlanModeGate（contextvar）
_current_plan_gate: contextvars.ContextVar[Optional[PlanModeGate]] = \
    contextvars.ContextVar("arh_plan_gate", default=None)


def init_plan_gate(session_id: Optional[str] = None) -> tuple:
    """初始化新的 PlanModeGate 并设置到 contextvar

    若 session_id 对应的 session 最近已 approved 过 plan，自动进入 execute 模式，
    免除用户反复审批之苦（20 分钟 TTL）。
    """
    gate = PlanModeGate()

    # Session 级短路
    if session_id:
        existing_summary = get_session_plan_status(session_id)
        if existing_summary:
            gate.approve_plan(summary=f"(session 内已 approved: {existing_summary[:80]})", turn=-1)

    token = _current_plan_gate.set(gate)
    return gate, token


def reset_plan_gate(token) -> None:
    # 跨 Context reset 容错（见 current.py._safe_reset）
    try:
        _current_plan_gate.reset(token)
    except (ValueError, LookupError, TypeError, AttributeError):
        try:
            _current_plan_gate.set(None)
        except Exception:
            pass


def get_current_plan_gate() -> Optional[PlanModeGate]:
    return _current_plan_gate.get()


def auto_skip_plan_for_simple_query(content: str) -> bool:
    """简单查询自动跳过 plan 模式"""
    if len(content) > 50:
        return False
    write_keywords = [
        "写", "创建", "新建", "生成", "改", "修改", "删", "跑", "执行",
        "编辑", "保存", "下载", "create", "write", "edit", "exec",
        "delete", "remove", "run", "build", "deploy", "调研", "报告",
    ]
    return not any(kw in content for kw in write_keywords)
