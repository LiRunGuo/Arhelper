"""
Agent Runtime — Agent 运行时

参考 OpenClaw 的 Agent Runtime 分层架构：
Gateway → AgentRuntime（单 Agent 的完整执行环境）→ Tools/Skills

核心类：
- AgentRequest / AgentResponse：Gateway↔Runtime 的通信契约
- RuntimeContext：Runtime 级运行时上下文（session/memory/persona）
- AgentRuntime：Agent 执行环境，组合 Pipeline + AgentLoop + Memory + Tools
"""

from arh.runtime.request import AgentRequest, AgentResponse
from arh.runtime.context import RuntimeContext
from arh.runtime.agent_runtime import AgentRuntime, create_default_runtime
from arh.runtime.process_manager import process_manager, ProcessManager, ProcessSession
from arh.runtime.fs_policy import fs_policy, FSPolicy, configure_fs_policy
from arh.runtime.task_store import task_store, TaskStore, Task
from arh.runtime.checkpoint import checkpoint_store, CheckpointStore, Snapshot, make_compact_with_checkpoint
from arh.runtime.approval import approval_gate, ApprovalGate, ApprovalRequest, SecurityConfig
from arh.runtime.plan_mode import PlanModeGate, PlanState, get_current_plan_gate
from arh.runtime.artifact_tracker import ArtifactTracker, ArtifactKind, get_current_tracker
from arh.runtime.abort import AbortScope, get_current_scope, set_current_scope, reset_current_scope

__all__ = [
    # 核心
    "AgentRequest",
    "AgentResponse",
    "RuntimeContext",
    "AgentRuntime",
    "create_default_runtime",
    # 进程
    "process_manager",
    "ProcessManager",
    "ProcessSession",
    # 文件系统
    "fs_policy",
    "FSPolicy",
    "configure_fs_policy",
    # 任务
    "task_store",
    "TaskStore",
    "Task",
    # 检查点
    "checkpoint_store",
    "CheckpointStore",
    "Snapshot",
    "make_compact_with_checkpoint",
    # 审批
    "approval_gate",
    "ApprovalGate",
    "ApprovalRequest",
    "SecurityConfig",
    # PlanMode
    "PlanModeGate",
    "PlanState",
    "get_current_plan_gate",
    # Artifacts
    "ArtifactTracker",
    "ArtifactKind",
    "get_current_tracker",
    # Abort
    "AbortScope",
    "get_current_scope",
    "set_current_scope",
    "reset_current_scope",
]
