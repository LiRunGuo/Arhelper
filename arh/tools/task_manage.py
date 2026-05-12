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
    "Manage task column table (TODO). Agent should use this tool to plan and track progress when starting complex tasks.\n"
    "Actions:\n"
    "- action='create' + subject + description: create new task\n"
    "- action='update' + task_id + (status/subject/...): update task (status: pending/in_progress/completed/deleted)\n"
    "- action='list' + (status/limit): list all tasks in current session\n"
    "- action='get' + task_id: view single task details\n"
    "- action='delete' + task_id: soft delete\n"
    "\n"
    "Best practices:\n"
    "1. Use create to plan before complex tasks (>= 3 steps)\n"
    "2. Update status to 'in_progress' before starting a step\n"
    "3. Update status to 'completed' immediately after finishing, don't batch\n"
    "4. Only allow one task in 'in_progress' at a time\n"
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
                    "description": "Operation type",
                    "enum": list(_VALID_ACTIONS),
                },
                "task_id": {
                    "type": "integer",
                    "description": "Task ID (required for update/get/delete)",
                },
                "subject": {
                    "type": "string",
                    "description": "Task title (imperative mood, e.g. 'Run tests')",
                },
                "description": {
                    "type": "string",
                    "description": "Detailed description (including acceptance criteria)",
                },
                "active_form": {
                    "type": "string",
                    "description": "Form displayed when in progress (e.g. 'Running tests')",
                },
                "status": {
                    "type": "string",
                    "enum": ["pending", "in_progress", "completed", "deleted"],
                    "description": "Task status (used when updating)",
                },
                "limit": {
                    "type": "integer",
                    "description": "Number of items returned by list (default 50)",
                },
                "include_deleted": {
                    "type": "boolean",
                    "description": "Whether to include deleted items in list (default false)",
                },
            },
            "required": ["action"],
        }

    def is_read_only(self) -> bool:
        return False

    def get_timeout(self) -> float:
        return 10.0

    def get_display_summary(self) -> str:
        return "Manage TODO task list"

    async def execute(self, **kwargs) -> ToolResult:
        action = self._require_str(kwargs, "action", "action")
        if action not in _VALID_ACTIONS:
            return ToolResult.input_error(
                f"Invalid action='{action}'. Valid actions: {', '.join(sorted(_VALID_ACTIONS))}",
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
                output=f"✓ Created task #{task.id}: {task.subject}",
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

        # Remaining actions require task_id
        task_id = kwargs.get("task_id")
        if task_id is None or not isinstance(task_id, int):
            return ToolResult.input_error(
                f"Parameter 'task_id' is required and must be an integer. "
                f"You provided: {type(task_id).__name__} = {task_id!r}",
                param="task_id",
            )

        # ---- get ----
        if action == "get":
            task = task_store.get(task_id)
            if task is None:
                return ToolResult.not_found_error(f"task #{task_id} not found")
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
                output=f"✓ Updated task #{task_id}: status={task.status} subject={task.subject}",
                data=task.to_dict(),
            )

        # ---- delete ----
        if action == "delete":
            ok = task_store.delete(task_id)
            if not ok:
                return ToolResult.not_found_error(f"task #{task_id} not found")
            return ToolResult.ok(output=f"✓ Deleted task #{task_id}", data={"id": task_id})

        return ToolResult.input_error(f"Unimplemented action: {action}")
