"""
process tool — 管理后台 shell session

参考 OpenClaw 's process tool，提供对 ProcessManager 中 session 's操作：
- list: column出所有 session
- poll: read自上次以来's新output（可阻塞wait）
- log: 同 poll（语义友好别名）
- write: 向 session stdin write数据
- kill: 终止 session process
- status: 查询 session status快照
"""

from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_VALID_ACTIONS = {"list", "poll", "log", "write", "kill", "status"}


_DESC = (
    "Manage shell sessions backgrounded by exec tool. Common usage:\n"
    "- action='list': list all sessions (with status, command, runtime)\n"
    "- action='poll' + session_id: read new output since last read (non-blocking)\n"
    "  optional wait_ms: if no new output, wait up to this many milliseconds\n"
    "- action='log' + session_id: same as poll (more intuitive semantics)\n"
    "- action='write' + session_id + data: write to stdin (suitable for interactive programs)\n"
    "  optional close_after=true: close stdin after writing\n"
    "- action='kill' + session_id: terminate process (default SIGTERM)\n"
    "  optional signal='KILL' for forced termination\n"
    "- action='status' + session_id: query session snapshot\n"
)


class ProcessTool(BaseTool):
    concurrency_class = "exclusive"

    """后台 session 管理tool"""

    @property
    def name(self) -> str:
        return "process"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "Operation type",
                    "enum": list(_VALID_ACTIONS),
                },
                "session_id": {
                    "type": "string",
                    "description": "Session id (required for all actions except list)",
                },
                "data": {
                    "type": "string",
                    "description": "Data to write to stdin (required for action=write)",
                },
                "close_after": {
                    "type": "boolean",
                    "description": "Close stdin after writing (action=write optional, default false)",
                },
                "signal": {
                    "type": "string",
                    "description": "Termination signal (action=kill optional, default TERM; optional KILL)",
                    "enum": ["TERM", "KILL"],
                },
                "max_bytes": {
                    "type": "integer",
                    "description": "Maximum characters returned by poll/log (default 8000)",
                },
                "wait_ms": {
                    "type": "integer",
                    "description": "Maximum milliseconds to wait when no new output (default 0=do not wait)",
                },
            },
            "required": ["action"],
        }

    def is_read_only(self) -> bool:
        # poll/log/list/status is读，write/kill is写。整体保守标记非只读。
        return False

    def get_timeout(self) -> float:
        # poll 可能有较长's wait_ms，宽放 30s
        return 60.0

    def get_display_summary(self) -> str:
        return "Manage background shell sessions"

    async def execute(self, **kwargs) -> ToolResult:
        action = self._require_str(kwargs, "action", "action")
        if action not in _VALID_ACTIONS:
            return ToolResult.input_error(
                f"Unsupported action='{action}'. Valid actions: {', '.join(sorted(_VALID_ACTIONS))}",
                param="action",
            )

        from arh.runtime.process_manager import process_manager

        # ---- list ----
        if action == "list":
            sessions = process_manager.list()
            if not sessions:
                return ToolResult.ok("when前没有任何 session", data={"sessions": []})
            lines = ["when前 session columntable:"]
            for s in sessions:
                lines.append(
                    f"  - {s['session_id']} [{s['status']}] "
                    f"exit={s.get('exit_code')} dur={s['duration_seconds']}s "
                    f"cmd={s['command'][:60]}"
                )
            return ToolResult.ok(
                output="\n".join(lines),
                data={"sessions": sessions, "count": len(sessions)},
            )

        # 其余 action 需要 session_id
        session_id = self._require_str(kwargs, "session_id", "session_id")

        # ---- status ----
        if action == "status":
            session = process_manager.get(session_id)
            if session is None:
                return ToolResult.not_found_error(f"session {session_id} not存in")
            return ToolResult.ok(
                output=str(session.snapshot()),
                data=session.snapshot(),
            )

        # ---- poll / log ----
        if action in ("poll", "log"):
            max_bytes = self._optional_int(kwargs, "max_bytes", default=8000, min_val=100, max_val=20000)
            wait_ms = self._optional_int(kwargs, "wait_ms", default=0, min_val=0, max_val=30000)
            result = await process_manager.read_new_output(
                session_id=session_id,
                max_bytes=max_bytes,
                wait_timeout=wait_ms / 1000.0,
            )
            if "error" in result:
                return ToolResult.not_found_error(result["error"])

            running = result["is_running"]
            exit_code = result.get("exit_code")
            output = result.get("output", "") or "(无新output)"
            status_line = (
                f"[run中]" if running
                else f"[已退出 exit_code={exit_code}]"
            )
            return ToolResult.ok(
                output=f"{status_line} session={session_id}\n\n{output}",
                data=result,
            )

        # ---- write ----
        if action == "write":
            data = kwargs.get("data", "")
            if not isinstance(data, str):
                return ToolResult.input_error(
                    f"Parameter 'data' must be a string, got {type(data).__name__}",
                    param="data",
                )
            close_after = bool(kwargs.get("close_after", False))
            result = await process_manager.write_stdin(session_id, data, close_after=close_after)
            if "error" in result:
                return ToolResult.input_error(result["error"])
            return ToolResult.ok(
                output=f"已write {result.get('written', 0)} 字节" + (" 并close stdin" if close_after else ""),
                data=result,
            )

        # ---- kill ----
        if action == "kill":
            signal_name = self._optional_str(kwargs, "signal", default="TERM").upper()
            if signal_name not in ("TERM", "KILL"):
                return ToolResult.input_error(
                    f"Signal only supports TERM or KILL, got '{signal_name}'",
                    param="signal",
                )
            result = await process_manager.kill(session_id, signal_name=signal_name)
            if "error" in result:
                return ToolResult.input_error(result["error"])
            return ToolResult.ok(
                output=f"已send SIG{signal_name} to session {session_id}",
                data=result,
            )

        # 防御性
        return ToolResult.input_error(f"Unimplemented action: {action}")
