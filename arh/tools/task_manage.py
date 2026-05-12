"""
task_manage tool — Agent 自主管理 TODO columntable

参考 Claude Code 's TaskCreate/TaskUpdate/TaskList/TaskGet 四件套，
merge为一个 action-based tool，便于 LLM 一处call。

最佳实践（write prompt）：
- 复杂task（>= 3 步）start前 create
- startexecute某步前 update(status=in_progress)
- complete后立刻 update(status=completed)
- not批量update，做完一个改一个
"""

from typing import Any, Dict, Optional

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_VALID_ACTIONS = {"create", "update", "list", "get", "delete"}


_DESC = (
    "管理taskcolumntable（TODO）。Agent 应instart复杂task时使用此tool规划+追踪进度。\n"
    "动作：\n"
    "- action='create' + subject + description: create新task\n"
    "- action='update' + task_id + (status/subject/...): updatetask（status: pending/in_progress/completed/deleted）\n"
    "- action='list' + (status/limit): column出when前会话's所有task\n"
    "- action='get' + task_id: 查看单个task详情\n"
    "- action='delete' + task_id: 软delete\n"
    "\n最佳实践：\n"
    "1. 复杂task（≥3 步）先用 create 规划\n"
    "2. start某步前先 update(status='in_progress')\n"
    "3. 做完一个立刻 update(status='completed')，not批量\n"
    "4. 同一时刻只允许一个task处于 in_progress"
)


class TaskManageTool(BaseTool):
    concurrency_class = "read_only"

    @property
    def name(self) -> str:
        return "task_manage"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "操作class型",
                    "enum": list(_VALID_ACTIONS),
                },
                "task_id": {
                    "type": "integer",
                    "description": "task ID（update/get/delete 必需）",
                },
                "subject": {
                    "type": "string",
                    "description": "tasktitle（祈使语气，如 'Run tests'）",
                },
                "description": {
                    "type": "string",
                    "description": "详细description（含验收标准）",
                },
                "active_form": {
                    "type": "string",
                    "description": "进row时形式（如 'Running tests'）",
                },
                "status": {
                    "type": "string",
                    "enum": ["pending", "in_progress", "completed", "deleted"],
                    "description": "taskstatus（update 时使用）",
                },
                "limit": {
                    "type": "integer",
                    "description": "list returncount（默认 50）",
                },
                "include_deleted": {
                    "type": "boolean",
                    "description": "list isnot包含已delete（默认 false）",
                },
            },
            "required": ["action"],
        }

    def is_read_only(self) -> bool:
        return False

    def get_timeout(self) -> float:
        return 10.0

    def get_display_summary(self) -> str:
        return "管理 TODO taskcolumntable"

    async def execute(self, **kwargs) -> ToolResult:
        action = self._require_str(kwargs, "action", "action")
        if action not in _VALID_ACTIONS:
            return ToolResult.input_error(
                f"非法 action={action}, optional: {', '.join(sorted(_VALID_ACTIONS))}",
                param="action",
            )

        # when前 session_id from contextvar 取
        from arh.runtime.current import get_current_session
        session = get_current_session()
        session_id = session.session_id if session else "default"

        from arh.runtime.task_store import task_store

        # ---- create ----
        if action == "create":
            subject = self._require_str(kwargs, "subject", "subject")
            description = self._optional_str(kwargs, "description")
            active_form = self._optional_str(kwargs, "active_form")
            try:
                task = task_store.create(
                    session_id=session_id,
                    subject=subject,
                    description=description,
                    active_form=active_form,
                )
            except Exception as e:
                return ToolResult.internal_error(f"createtaskfailed: {e}")
            return ToolResult.ok(
                output=f"✓ 已createtask #{task.id}: {task.subject}",
                data=task.to_dict(),
            )

        # ---- list ----
        if action == "list":
            limit = self._optional_int(kwargs, "limit", default=50, min_val=1, max_val=200)
            include_deleted = bool(kwargs.get("include_deleted", False))
            status = self._optional_str(kwargs, "status")
            tasks = task_store.list(
                session_id=session_id,
                status=status if status else None,
                include_deleted=include_deleted,
                limit=limit,
            )
            if not tasks:
                return ToolResult.ok("when前会话没有task", data={"tasks": [], "count": 0})
            lines = [f"taskcolumntable（{len(tasks)} 个）:"]
            for t in tasks:
                lines.append(f"  {t.to_summary()}")
                if t.description:
                    lines.append(f"      {t.description[:80]}")
            return ToolResult.ok(
                output="\n".join(lines),
                data={"tasks": [t.to_dict() for t in tasks], "count": len(tasks)},
            )

        # 其余 action 需要 task_id
        task_id = kwargs.get("task_id")
        if task_id is None or not isinstance(task_id, int):
            return ToolResult.input_error("task_id 必填且requiredisinteger", param="task_id")

        # ---- get ----
        if action == "get":
            task = task_store.get(task_id)
            if task is None:
                return ToolResult.not_found_error(f"task #{task_id} not存in")
            lines = [
                f"task #{task.id}",
                f"  status: {task.status}",
                f"  title: {task.subject}",
            ]
            if task.active_form:
                lines.append(f"  进row时: {task.active_form}")
            if task.description:
                lines.append(f"  description: {task.description}")
            if task.metadata:
                lines.append(f"  元数据: {task.metadata}")
            return ToolResult.ok(output="\n".join(lines), data=task.to_dict())

        # ---- update ----
        if action == "update":
            try:
                task = task_store.update(
                    task_id=task_id,
                    status=kwargs.get("status"),
                    subject=kwargs.get("subject"),
                    description=kwargs.get("description"),
                    active_form=kwargs.get("active_form"),
                )
            except ValueError as e:
                return ToolResult.input_error(str(e))
            except Exception as e:
                return ToolResult.internal_error(str(e))

            if task is None:
                return ToolResult.not_found_error(f"task #{task_id} not存in")
            return ToolResult.ok(
                output=f"✓ 已updatetask #{task_id}: status={task.status} subject={task.subject}",
                data=task.to_dict(),
            )

        # ---- delete ----
        if action == "delete":
            ok = task_store.delete(task_id)
            if not ok:
                return ToolResult.not_found_error(f"task #{task_id} not存in")
            return ToolResult.ok(output=f"✓ 已deletetask #{task_id}", data={"id": task_id})

        return ToolResult.input_error(f"未实现's action: {action}")
