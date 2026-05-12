"""
resume tool — from checkpoint resumeinterrupt'stask

用户/Agent 可以column出最近'scheck点并选择resume一个 task，
让 Agent from快照statuscontinueexecute（messages 已resume，max_turns 重新计数）。
"""

from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "Resume an interrupted task from a saved checkpoint, allowing the Agent to continue execution from the interrupt point.\n"
    "Actions:\n"
    "- action='list': list recent checkpoints (with task_id, turn, save time)\n"
    "- action='resume' + task_id: resume specified task's execution (continue using previously saved messages)\n"
    "- action='delete' + task_id: delete a checkpoint\n"
    "\n"
    "Typical scenario: after network interrupt/restart during long task execution, user uses /resume <task_id> to let Agent continue.\n"
)


class ResumeTaskTool(BaseTool):
    concurrency_class = "exclusive"

    @property
    def name(self) -> str:
        return "resume_task"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "resume", "delete"],
                    "description": "Operation type",
                },
                "task_id": {
                    "type": "integer",
                    "description": "Task ID (required for resume/delete)",
                },
                "limit": {
                    "type": "integer",
                    "description": "Number of items returned by list (default 20)",
                },
            },
            "required": ["action"],
        }

    def is_read_only(self) -> bool:
        return False

    def get_timeout(self) -> float:
        return 300.0  # resume 可能跑很长

    def get_display_summary(self) -> str:
        return "resumeinterrupt'stask"

    async def execute(self, **kwargs) -> ToolResult:
        action = self._require_str(kwargs, "action", "action")
        if action not in ("list", "resume", "delete"):
            return ToolResult.input_error(f"Invalid action={action}", param="action")

        from arh.runtime.checkpoint import checkpoint_store

        # ---- list ----
        if action == "list":
            limit = self._optional_int(kwargs, "limit", default=20, min_val=1, max_val=100)
            recent = checkpoint_store.list_recent(limit=limit)
            if not recent:
                return ToolResult.ok("when前没有可resume's checkpoint", data={"checkpoints": []})
            lines = [f"最近 {len(recent)} 个 checkpoint:"]
            for r in recent:
                lines.append(
                    f"  task #{r['task_id']:<6} turn={r['turn']:<3} "
                    f"runtime={r['runtime_id']:<10} session={r['session_id'][:30]} "
                    f"saved={r['saved_at_iso']}"
                )
            return ToolResult.ok(
                output="\n".join(lines),
                data={"checkpoints": recent, "count": len(recent)},
            )

        # 其余 action 需要 task_id
        task_id = kwargs.get("task_id")
        if task_id is None or not isinstance(task_id, int):
            return ToolResult.input_error(
                f"Parameter 'task_id' is required and must be an integer, got {type(task_id).__name__}",
                param="task_id",
            )

        # ---- delete ----
        if action == "delete":
            ok = checkpoint_store.delete(task_id)
            if not ok:
                return ToolResult.not_found_error(f"checkpoint task_id={task_id} not found")
            return ToolResult.ok(f"✓ Deleted checkpoint task_id={task_id}")

        # ---- resume ----
        if action == "resume":
            from arh.runtime.current import get_current_runtime
            runtime = get_current_runtime()
            if runtime is None:
                return ToolResult.internal_error("无when前 Runtime 上下文，无法 resume")

            try:
                logger.info(f"[resume_task] from checkpoint task_id={task_id} resume")
                response = await runtime.resume(task_id)
            except Exception as e:
                logger.error(f"[resume_task] failed: {e}", exc_info=True)
                return ToolResult.internal_error(str(e))

            if response.is_error:
                return ToolResult.internal_error(response.error_message or response.reply)

            return ToolResult.ok(
                output=response.reply,
                data={
                    "task_id": task_id,
                    "tool_calls_made": response.tool_calls_made,
                    "turns": response.turns,
                },
            )

        return ToolResult.input_error(f"Unimplemented action: {action}")
