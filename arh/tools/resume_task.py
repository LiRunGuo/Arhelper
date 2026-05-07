"""
resume 工具 — 从 checkpoint 恢复中断的任务

用户/Agent 可以列出最近的检查点并选择恢复一个 task，
让 Agent 从快照状态继续执行（messages 已恢复，max_turns 重新计数）。
"""

from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "从已保存的 checkpoint 恢复一个被中断的任务，让 Agent 从中断点继续执行。\n"
    "动作：\n"
    "- action='list': 列出最近的检查点（含 task_id、turn、保存时间）\n"
    "- action='resume' + task_id: 恢复指定 task 的执行（使用上次保存的 messages 续跑）\n"
    "- action='delete' + task_id: 删除某个 checkpoint\n"
    "\n典型场景：长任务执行中网络中断/重启后，用户用 /resume <task_id> 让 Agent 接着干。"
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
                    "description": "操作类型",
                },
                "task_id": {
                    "type": "integer",
                    "description": "任务 ID（resume/delete 必需）",
                },
                "limit": {
                    "type": "integer",
                    "description": "list 返回数量（默认 20）",
                },
            },
            "required": ["action"],
        }

    def is_read_only(self) -> bool:
        return False

    def get_timeout(self) -> float:
        return 300.0  # resume 可能跑很长

    def get_display_summary(self) -> str:
        return "恢复中断的任务"

    async def execute(self, **kwargs) -> ToolResult:
        action = self._require_str(kwargs, "action", "action")
        if action not in ("list", "resume", "delete"):
            return ToolResult.input_error(f"非法 action={action}", param="action")

        from arh.runtime.checkpoint import checkpoint_store

        # ---- list ----
        if action == "list":
            limit = self._optional_int(kwargs, "limit", default=20, min_val=1, max_val=100)
            recent = checkpoint_store.list_recent(limit=limit)
            if not recent:
                return ToolResult.ok("当前没有可恢复的 checkpoint", data={"checkpoints": []})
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
            return ToolResult.input_error("task_id 必填且必须是整数", param="task_id")

        # ---- delete ----
        if action == "delete":
            ok = checkpoint_store.delete(task_id)
            if not ok:
                return ToolResult.not_found_error(f"checkpoint task_id={task_id} 不存在")
            return ToolResult.ok(f"✓ 已删除 checkpoint task_id={task_id}")

        # ---- resume ----
        if action == "resume":
            from arh.runtime.current import get_current_runtime
            runtime = get_current_runtime()
            if runtime is None:
                return ToolResult.internal_error("无当前 Runtime 上下文，无法 resume")

            try:
                logger.info(f"[resume_task] 从 checkpoint task_id={task_id} 恢复")
                response = await runtime.resume(task_id)
            except Exception as e:
                logger.error(f"[resume_task] 失败: {e}", exc_info=True)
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

        return ToolResult.input_error(f"未实现的 action: {action}")
