"""
StreamEvent — Agent executeed程's流式事件

参考 OpenHarness engine/stream_events.py、OpenClaw stream.ts、
Claude Code StreamingToolExecutor 's事件模型。

所有事件都is dataclass，统一父class StreamEvent 便于class型标注。

AgentLoop / AgentRuntime 's stream method yield 这些事件，
Gateway / CLI / WebSocket 订阅并实时渲染。
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class StreamEventKind(str, Enum):
    """事件class型枚举（便于 switch-case 式分发）"""
    STREAM_START = "stream_start"
    STREAM_END = "stream_end"

    TEXT_DELTA = "text_delta"
    TEXT_COMPLETE = "text_complete"

    LLM_CALL_START = "llm_call_start"
    LLM_CALL_END = "llm_call_end"

    TOOL_CALL_START = "tool_call_start"
    TOOL_CALL_PROGRESS = "tool_call_progress"
    TOOL_CALL_COMPLETE = "tool_call_complete"
    TOOL_CALL_ERROR = "tool_call_error"

    PLAN_MODE_ENTER = "plan_mode_enter"
    PLAN_MODE_EXIT = "plan_mode_exit"
    PLAN_GATE_BLOCKED = "plan_gate_blocked"

    MEMORY_RECALL = "memory_recall"
    COMPACTION = "compaction"

    TURN_START = "turn_start"
    TURN_END = "turn_end"

    ABORT = "abort"
    ERROR = "error"


@dataclass
class StreamEvent:
    """所有事件's基class"""
    kind: StreamEventKind
    # optionalfield（各子class按需pad）
    timestamp: float = 0.0

    def __post_init__(self):
        if self.timestamp == 0.0:
            import time
            self.timestamp = time.time()

    def to_dict(self) -> Dict[str, Any]:
        """序column化为 dict（方便 WebSocket/JSON 传输）"""
        from dataclasses import asdict
        d = asdict(self)
        # Enum 转 str
        if isinstance(d.get("kind"), StreamEventKind):
            d["kind"] = d["kind"].value
        return d


# ---- 具体事件class型 ----

@dataclass
class StreamStart(StreamEvent):
    """Agent executestart"""
    kind: StreamEventKind = StreamEventKind.STREAM_START
    session_id: str = ""
    runtime_id: str = ""
    user_query: str = ""


@dataclass
class StreamEnd(StreamEvent):
    """Agent executeend"""
    kind: StreamEventKind = StreamEventKind.STREAM_END
    total_turns: int = 0
    total_tool_calls: int = 0
    total_tokens: int = 0
    success: bool = True


@dataclass
class TextDelta(StreamEvent):
    """LLM generate's文本增量（流式output用）"""
    kind: StreamEventKind = StreamEventKind.TEXT_DELTA
    delta: str = ""


@dataclass
class TextComplete(StreamEvent):
    """LLM 完整文本（最终 reply or某轮完整output）

    format 控制渲染器如何展示：
    - "markdown"（默认，LLM 回复）：走 Rich Markdown 渲染
    - "plain":   纯文本预format化output（等宽commandtable格、/help、/status 等）
    - "ansi":    文本已含 ANSI 码，直接打

    is_amendment 为 True 时table示这is对"已渲染's最终 reply"'s追加/补充
    （例如 artifact 摘要、queue提示），渲染器应以轻量样式（Rule+简洁文字）
    呈现，而notis再画一个完整's Panel，避免出现duplicate回复's观感。
    此时 text 只应包含"新增's部分"，not要把整段 reply 再塞进来。
    """
    kind: StreamEventKind = StreamEventKind.TEXT_COMPLETE
    text: str = ""
    is_final: bool = False
    format: str = "markdown"
    is_amendment: bool = False


@dataclass
class LLMCallStart(StreamEvent):
    kind: StreamEventKind = StreamEventKind.LLM_CALL_START
    model: str = ""
    turn: int = 0
    message_count: int = 0


@dataclass
class LLMCallEnd(StreamEvent):
    kind: StreamEventKind = StreamEventKind.LLM_CALL_END
    turn: int = 0
    tokens: int = 0
    duration_ms: int = 0
    has_tool_calls: bool = False


@dataclass
class ToolCallStart(StreamEvent):
    """toolstartexecute"""
    kind: StreamEventKind = StreamEventKind.TOOL_CALL_START
    tool_call_id: str = ""
    tool_name: str = ""
    args: Dict[str, Any] = field(default_factory=dict)
    summary: str = ""   # 来自 tool.get_display_summary()


@dataclass
class ToolCallProgress(StreamEvent):
    """toolexecute中's进度update（如 exec 's stdout 片段）"""
    kind: StreamEventKind = StreamEventKind.TOOL_CALL_PROGRESS
    tool_call_id: str = ""
    tool_name: str = ""
    chunk: str = ""           # 进度文本
    progress_pct: Optional[float] = None


@dataclass
class ToolCallComplete(StreamEvent):
    """toolexecutesuccess"""
    kind: StreamEventKind = StreamEventKind.TOOL_CALL_COMPLETE
    tool_call_id: str = ""
    tool_name: str = ""
    output_preview: str = ""   # 截断后's结果摘要
    duration_ms: int = 0
    # Diff fields for file editing tools (write_file, edit_file)
    old_content: Optional[str] = None  # File content before edit
    new_content: Optional[str] = None  # File content after edit
    filename: str = ""                  # File path for diff display


@dataclass
class ToolCallError(StreamEvent):
    """toolexecutefailed"""
    kind: StreamEventKind = StreamEventKind.TOOL_CALL_ERROR
    tool_call_id: str = ""
    tool_name: str = ""
    error: str = ""
    error_category: Optional[str] = None
    duration_ms: int = 0


@dataclass
class PlanModeEnter(StreamEvent):
    """进入 Plan mode（只读tool）"""
    kind: StreamEventKind = StreamEventKind.PLAN_MODE_ENTER
    reason: str = ""


@dataclass
class PlanModeExit(StreamEvent):
    """退出 Plan mode（用户审批通ed，可executewritetool）"""
    kind: StreamEventKind = StreamEventKind.PLAN_MODE_EXIT
    plan_summary: str = ""


@dataclass
class PlanGateBlocked(StreamEvent):
    """write性toolin Plan mode下被拦截"""
    kind: StreamEventKind = StreamEventKind.PLAN_GATE_BLOCKED
    tool_name: str = ""
    reason: str = ""


@dataclass
class MemoryRecall(StreamEvent):
    """相关记忆召回"""
    kind: StreamEventKind = StreamEventKind.MEMORY_RECALL
    query: str = ""
    recalled_memories: List[Dict[str, Any]] = field(default_factory=list)  # [{name, score}]


@dataclass
class Compaction(StreamEvent):
    """上下文compress"""
    kind: StreamEventKind = StreamEventKind.COMPACTION
    tokens_before: int = 0
    tokens_after: int = 0
    messages_kept: int = 0


@dataclass
class TurnStart(StreamEvent):
    """Agent loop's某一轮start"""
    kind: StreamEventKind = StreamEventKind.TURN_START
    turn: int = 0


@dataclass
class TurnEnd(StreamEvent):
    kind: StreamEventKind = StreamEventKind.TURN_END
    turn: int = 0
    tool_calls_in_turn: int = 0


@dataclass
class AbortEvent(StreamEvent):
    """task被用户orsystem中止"""
    kind: StreamEventKind = StreamEventKind.ABORT
    reason: str = ""


@dataclass
class ErrorEvent(StreamEvent):
    """executeed程中出现's致命error"""
    kind: StreamEventKind = StreamEventKind.ERROR
    message: str = ""
    stage: str = ""   # 哪一步出错（llm_call / tool_exec / pipeline 等）


# ---- class型别名 ----

AnyStreamEvent = StreamEvent  # 所有子class都继承自 StreamEvent


__all__ = [
    "StreamEventKind",
    "StreamEvent",
    "AnyStreamEvent",
    "StreamStart", "StreamEnd",
    "TextDelta", "TextComplete",
    "LLMCallStart", "LLMCallEnd",
    "ToolCallStart", "ToolCallProgress", "ToolCallComplete", "ToolCallError",
    "PlanModeEnter", "PlanModeExit", "PlanGateBlocked",
    "MemoryRecall", "Compaction",
    "TurnStart", "TurnEnd",
    "AbortEvent", "ErrorEvent",
]
