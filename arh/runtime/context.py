"""
Runtime 运行时上下文

在 AgentRuntime 内部贯穿的上下文对象。
包含：session、memory 快照、tool 策略、persona、父 Runtime 引用等。

SubAgent 可以继承父 Runtime 的 RuntimeContext（只读副本）。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from arh.gateway.session_store import SessionInfo


@dataclass
class RuntimeContext:
    """Runtime 运行时上下文

    每次 dispatch() 调用会创建一个 RuntimeContext，包含本次调用的全部环境：
    - session: 会话信息
    - tool_allow/tool_deny: 工具策略（None 表示不限制）
    - max_turns: 本次最大工具调用轮数
    - persona_id: 使用的 persona
    - depth: 用于 SubAgent 限深（父=0，子=1，孙=2...）
    - parent_runtime_id: 若为 SubAgent，记录父 Runtime id
    - memory_scope: "shared" | "isolated"（SubAgent 可选独立 memory）
    - extra: 插件/工具可附加的额外数据
    """
    session: SessionInfo
    tool_allow: Optional[List[str]] = None
    tool_deny: Optional[List[str]] = None
    max_turns: int = 10
    persona_id: Optional[str] = None
    depth: int = 0
    parent_runtime_id: Optional[str] = None
    memory_scope: str = "shared"
    extra: Dict[str, Any] = field(default_factory=dict)
