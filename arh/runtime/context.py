"""
Runtime run时上下文

in AgentRuntime 内部贯穿's上下文object。
包含：session、memory 快照、tool 策略、persona、父 Runtime 引用等。

SubAgent 可以继承父 Runtime 's RuntimeContext（只读副本）。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from arh.gateway.session_store import SessionInfo


@dataclass
class RuntimeContext:
    """Runtime run时上下文

    每次 dispatch() call会create一个 RuntimeContext，包含本次call's全部环境：
    - session: 会话info
    - tool_allow/tool_deny: tool策略（None table示not限制）
    - max_turns: 本次最大toolcall轮数
    - persona_id: 使用's persona
    - depth: 用于 SubAgent 限深（父=0，子=1，孙=2...）
    - parent_runtime_id: 若为 SubAgent，记录父 Runtime id
    - memory_scope: "shared" | "isolated"（SubAgent optionalisolated memory）
    - extra: 插件/tool可附加's额外数据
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
