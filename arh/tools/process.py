"""
process 工具 — 管理后台 shell session

参考 OpenClaw 的 process 工具，提供对 ProcessManager 中 session 的操作：
- list: 列出所有 session
- poll: 读取自上次以来的新输出（可阻塞等待）
- log: 同 poll（语义友好别名）
- write: 向 session stdin 写入数据
- kill: 终止 session 进程
- status: 查询 session 状态快照
"""

from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_VALID_ACTIONS = {"list", "poll", "log", "write", "kill", "status"}


_DESC = (
    "管理由 exec 工具背景化的 shell session。常见用法：\n"
    "- action='list': 列出所有 session（含状态、命令、运行时长）\n"
    "- action='poll' + session_id: 读取自上次读取以来的新输出（不阻塞）\n"
    "  可选 wait_ms：若当前无新输出，最多等待这么多毫秒\n"
    "- action='log' + session_id: 同 poll（语义更直白）\n"
    "- action='write' + session_id + data: 向 stdin 写入（适合交互式程序）\n"
    "  可选 close_after=true：写完后关闭 stdin\n"
    "- action='kill' + session_id: 终止进程（默认 SIGTERM）\n"
    "  可选 signal='KILL' 强制终止\n"
    "- action='status' + session_id: 查询 session 快照"
)


class ProcessTool(BaseTool):
    concurrency_class = "exclusive"

    """后台 session 管理工具"""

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
                    "description": "操作类型",
                    "enum": list(_VALID_ACTIONS),
                },
                "session_id": {
                    "type": "string",
                    "description": "session id（list 之外的所有 action 必需）",
                },
                "data": {
                    "type": "string",
                    "description": "要写入 stdin 的数据（action=write 必需）",
                },
                "close_after": {
                    "type": "boolean",
                    "description": "写完后关闭 stdin（action=write 可选，默认 false）",
                },
                "signal": {
                    "type": "string",
                    "description": "终止信号（action=kill 可选，默认 TERM；可选 KILL）",
                    "enum": ["TERM", "KILL"],
                },
                "max_bytes": {
                    "type": "integer",
                    "description": "poll/log 单次返回的最大字符数（默认 8000）",
                },
                "wait_ms": {
                    "type": "integer",
                    "description": "poll/log 在无新输出时最多等待的毫秒数（默认 0=不等）",
                },
            },
            "required": ["action"],
        }

    def is_read_only(self) -> bool:
        # poll/log/list/status 是读，write/kill 是写。整体保守标记非只读。
        return False

    def get_timeout(self) -> float:
        # poll 可能有较长的 wait_ms，宽放 30s
        return 60.0

    def get_display_summary(self) -> str:
        return "管理后台 shell session"

    async def execute(self, **kwargs) -> ToolResult:
        action = self._require_str(kwargs, "action", "action")
        if action not in _VALID_ACTIONS:
            return ToolResult.input_error(
                f"不支持的 action='{action}'，可选: {', '.join(sorted(_VALID_ACTIONS))}",
                param="action",
            )

        from arh.runtime.process_manager import process_manager

        # ---- list ----
        if action == "list":
            sessions = process_manager.list()
            if not sessions:
                return ToolResult.ok("当前没有任何 session", data={"sessions": []})
            lines = ["当前 session 列表:"]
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
                return ToolResult.not_found_error(f"session {session_id} 不存在")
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
            output = result.get("output", "") or "(无新输出)"
            status_line = (
                f"[运行中]" if running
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
                return ToolResult.input_error("data 必须是字符串", param="data")
            close_after = bool(kwargs.get("close_after", False))
            result = await process_manager.write_stdin(session_id, data, close_after=close_after)
            if "error" in result:
                return ToolResult.input_error(result["error"])
            return ToolResult.ok(
                output=f"已写入 {result.get('written', 0)} 字节" + (" 并关闭 stdin" if close_after else ""),
                data=result,
            )

        # ---- kill ----
        if action == "kill":
            signal_name = self._optional_str(kwargs, "signal", default="TERM").upper()
            if signal_name not in ("TERM", "KILL"):
                return ToolResult.input_error("signal 仅支持 TERM 或 KILL", param="signal")
            result = await process_manager.kill(session_id, signal_name=signal_name)
            if "error" in result:
                return ToolResult.input_error(result["error"])
            return ToolResult.ok(
                output=f"已发送 SIG{signal_name} 到 session {session_id}",
                data=result,
            )

        # 防御性
        return ToolResult.input_error(f"未实现的 action: {action}")
