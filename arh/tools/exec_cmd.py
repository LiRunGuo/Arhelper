"""
exec tool - execute shell commands

Reference OpenClaw's exec tool design:
- Default foreground execution, completes within yieldMs milliseconds → returns full output
- Exceeds yieldMs without completion → auto background, returns session_id for subsequent process tool queries
- Explicit background=True → immediate background

Security:
- Commands executed via shell (/bin/sh -c), user is responsible for input
- Dangerous commands can be intercepted via ApprovalGate (Phase H)
- workdir optionally limited to workspace (assisted by fs_policy)
"""

import asyncio
import time
from typing import Any, Dict, Optional

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)

_DESC = (
    "Execute shell command (/bin/sh -c). Supports foreground/background mode.\n"
    "- Default foreground: returns full stdout+stderr with exit_code if completed within yield_ms ms\n"
    "- Timeout not completed: auto background, returns session_id for process tool to query/control\n"
    "- background=true: immediate background\n"
    "\nUse cases: run tests / build / training scripts / file processing / git operations, etc."
)


class ExecTool(BaseTool):
    concurrency_class = "exclusive"

    """Execute shell command"""

    @property
    def name(self) -> str:
        return "exec"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Shell command to execute",
                },
                "workdir": {
                    "type": "string",
                    "description": "Working directory (optional, default current directory)",
                },
                "env": {
                    "type": "object",
                    "description": "Environment variable dict (optional, merged with current environment)",
                    "additionalProperties": {"type": "string"},
                },
                "wait_ms": {
                    "type": "integer",
                    "description": "Foreground wait time in milliseconds (default 10000 = 10 seconds). If the command doesn't finish within this time, it auto-transitions to background mode.",
                },
                "background": {
                    "type": "boolean",
                    "description": "Whether to start in background mode immediately. Default false.",
                },
                "timeout": {
                    "type": "integer",
                    "description": "Total execution timeout in seconds (default 0 = unlimited). In background mode, will attempt to terminate the process after timeout.",
                },
            },
            "required": ["command"],
        }

    def is_read_only(self) -> bool:
        return False  # command may modify files/system state

    def requires_plan(self) -> bool:
        return True

    def get_timeout(self) -> float:
        # Tool's own asyncio.wait_for outer timeout (excluding approval wait)
        # Actual command timeout controlled by yield_ms + timeout parameters
        # Set to 180s: longer requires background=True mode
        return 180.0

    def get_max_result_chars(self) -> int:
        return 12000  # commandoutput可能较长

    def get_display_summary(self) -> str:
        return "Execute shell command"

    async def execute(self, **kwargs) -> ToolResult:
        command = self._require_str(kwargs, "command", "command")
        workdir = self._optional_str(kwargs, "workdir")
        env = kwargs.get("env") or {}
        # Accept both wait_ms (new) and yield_ms (legacy) for backward compatibility
        wait_ms = self._optional_int(kwargs, "wait_ms", default=None, min_val=0, max_val=600000)
        if wait_ms is None:
            wait_ms = self._optional_int(kwargs, "yield_ms", default=10000, min_val=0, max_val=600000)
        background = bool(kwargs.get("background", False))
        timeout_seconds = self._optional_int(kwargs, "timeout", default=0, min_val=0, max_val=7200)

        # env requiredis {str: str}
        if env and not isinstance(env, dict):
            return ToolResult.input_error("env must be a dict")
        env_str = {str(k): str(v) for k, v in env.items()} if env else None

        # NOTE: 审批（approval_gate.check_exec）ed由 AgentLoop._execute_single in
        # asyncio.wait_for 之外统一process，这里not再duplicate询问。这样审批wait y/N
        # 'stimenot会计入 tool.get_timeout()。

        from arh.runtime.process_manager import process_manager
        try:
            session = await process_manager.spawn(
                command=command,
                workdir=workdir or None,
                env=env_str,
            )
        except Exception as e:
            logger.error(f"[exec] spawn failed: {e}", exc_info=True)
            return ToolResult.internal_error(f"startprocessfailed: {e}")

        logger.info(f"[exec] session={session.session_id} cmd={command[:80]!r} bg={background}")

        # 立即后台：return session_id
        if background:
            return ToolResult.ok(
                output=f"edin后台start: session_id={session.session_id}\ncommand: {command[:200]}",
                data={
                    "status": "running",
                    "session_id": session.session_id,
                    "command": command,
                    "mode": "background",
                },
            )

        # Foreground: wait wait_ms or process ends
        yield_seconds = wait_ms / 1000.0
        exited = await process_manager.wait_for_exit(session.session_id, timeout=yield_seconds)

        # 若超ed yield_ms 仍未end + 指定总 timeout，continue等
        if not exited and timeout_seconds > 0:
            remaining = timeout_seconds - yield_seconds
            if remaining > 0:
                exited = await process_manager.wait_for_exit(session.session_id, timeout=remaining)
            if not exited:
                # 超ed总timeout：尝试 terminate
                await process_manager.kill(session.session_id, signal_name="TERM")
                await process_manager.wait_for_exit(session.session_id, timeout=2.0)
                # 仍未退出 → kill -9
                refreshed = process_manager.get(session.session_id)
                if refreshed and refreshed.is_running:
                    await process_manager.kill(session.session_id, signal_name="KILL")

        # readoutput
        chunk = await process_manager.read_new_output(session.session_id, max_bytes=20000)
        output = chunk.get("output", "")
        still_running = chunk.get("is_running", False)
        exit_code = chunk.get("exit_code")

        if still_running:
            # Foreground timed out but has partial output + session_id
            return ToolResult.ok(
                output=(
                    f"Command still running (exceeded wait_ms={wait_ms}ms, auto-backgrounded).\n"
                    f"session_id={session.session_id}\n"
                    f"Use process tool (action=poll or log) to check progress.\n"
                    f"\n--- Output so far ---\n{output}"
                ),
                data={
                    "status": "running",
                    "session_id": session.session_id,
                    "command": command,
                    "mode": "foreground_yielded",
                    "partial_output": output,
                },
            )

        # Exited
        success = exit_code == 0
        header = (
            f"✓ Command completed, exit_code={exit_code}"
            if success else
            f"✗ commandfailed exit_code={exit_code}"
        )
        body = output if output else "(无output)"
        return ToolResult.ok(
            output=f"{header}\nsession={session.session_id}\n\n--- output ---\n{body}",
            data={
                "status": "exited",
                "session_id": session.session_id,
                "exit_code": exit_code,
                "command": command,
                "output": output,
                "success": success,
            },
        )
