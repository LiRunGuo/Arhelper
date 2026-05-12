"""
Agent Runtime — Agent run时

参考 OpenClaw 's Agent Runtime 分层架构：
Gateway → AgentRuntime（单 Agent 's完整execute环境）→ Tools/Skills

核心class：
- AgentRequest / AgentResponse：Gateway↔Runtime 's通信契约
- RuntimeContext：Runtime 级run时上下文（session/memory/persona）
- AgentRuntime：Agent execute环境，组合 AgentLoop + Memory + Tools + PreDispatchHook
"""

from arh.runtime.request import AgentRequest, AgentResponse
from arh.runtime.context import RuntimeContext
from arh.runtime.agent_runtime import AgentRuntime, create_default_runtime
from arh.runtime.process_manager import process_manager, ProcessManager, ProcessSession
from arh.runtime.fs_policy import fs_policy, FSPolicy, configure_fs_policy
from arh.runtime.task_store import task_store, TaskStore, Task
from arh.runtime.checkpoint import checkpoint_store, CheckpointStore, Snapshot, make_compact_with_checkpoint
from arh.runtime.approval import approval_gate, ApprovalGate, ApprovalRequest, SecurityConfig
from arh.runtime.permission_mode import (
    PermissionMode, PermissionState, get_state as get_permission_state,
    set_mode as set_permission_mode, get_current_state as get_current_permission_state,
)
from arh.runtime.predispatch import (
    PreDispatchHook, get_default_hooks as get_default_predispatch_hooks,
    plugin_dispatch_hook, intent_handle_hook,
)
from arh.runtime.artifact_tracker import ArtifactTracker, ArtifactKind, get_current_tracker
from arh.runtime.abort import AbortScope, get_current_scope, set_current_scope, reset_current_scope

__all__ = [
    # 核心
    "AgentRequest",
    "AgentResponse",
    "RuntimeContext",
    "AgentRuntime",
    "create_default_runtime",
    # process
    "process_manager",
    "ProcessManager",
    "ProcessSession",
    # filesystem
    "fs_policy",
    "FSPolicy",
    "configure_fs_policy",
    # task
    "task_store",
    "TaskStore",
    "Task",
    # check点
    "checkpoint_store",
    "CheckpointStore",
    "Snapshot",
    "make_compact_with_checkpoint",
    # 审批
    "approval_gate",
    "ApprovalGate",
    "ApprovalRequest",
    "SecurityConfig",
    # PermissionMode（替代旧 PlanModeGate）
    "PermissionMode",
    "PermissionState",
    "get_permission_state",
    "set_permission_mode",
    "get_current_permission_state",
    # PreDispatchHook
    "PreDispatchHook",
    "get_default_predispatch_hooks",
    "plugin_dispatch_hook",
    "intent_handle_hook",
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
