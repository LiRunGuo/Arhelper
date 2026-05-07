"""
task_manage 工具 — Agent 自主管理 TODO 列表

参考 Claude Code 的 TaskCreate/TaskUpdate/TaskList/TaskGet 四件套，
合并为一个 action-based 工具，便于 LLM 一处调用。

最佳实践（写入 prompt）：
- 复杂任务（>= 3 步）开始前 create
- 开始执行某步前 update(status=in_progress)
- 完成后立刻 update(status=completed)
- 不批量更新，做完一个改一个
"""

from typing import Any, Dict, Optional

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_VALID_ACTIONS = {"create", "update", "list", "get", "delete"}


_DESC = (
    "管理任务列表（TODO）。Agent 应在开始复杂任务时使用此工具规划+追踪进度。\n"
    "动作：\n"
    "- action='create' + subject + description: 创建新任务\n"
    "- action='update' + task_id + (status/subject/...): 更新任务（status: pending/in_progress/completed/deleted）\n"
    "- action='list' + (status/limit): 列出当前会话的所有任务\n"
    "- action='get' + task_id: 查看单个任务详情\n"
    "- action='delete' + task_id: 软删除\n"
    "\n最佳实践：\n"
    "1. 复杂任务（≥3 步）先用 create 规划\n"
    "2. 开始某步前先 update(status='in_progress')\n"
    "3. 做完一个立刻 update(status='completed')，不批量\n"
    "4. 同一时刻只允许一个任务处于 in_progress"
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
                    "description": "操作类型",
                    "enum": list(_VALID_ACTIONS),
                },
                "task_id": {
                    "type": "integer",
                    "description": "任务 ID（update/get/delete 必需）",
                },
                "subject": {
                    "type": "string",
                    "description": "任务标题（祈使语气，如 'Run tests'）",
                },
                "description": {
                    "type": "string",
                    "description": "详细描述（含验收标准）",
                },
                "active_form": {
                    "type": "string",
                    "description": "进行时形式（如 'Running tests'）",
                },
                "status": {
                    "type": "string",
                    "enum": ["pending", "in_progress", "completed", "deleted"],
                    "description": "任务状态（update 时使用）",
                },
                "limit": {
                    "type": "integer",
                    "description": "list 返回数量（默认 50）",
                },
                "include_deleted": {
                    "type": "boolean",
                    "description": "list 是否包含已删除（默认 false）",
                },
            },
            "required": ["action"],
        }

    def is_read_only(self) -> bool:
        return False

    def get_timeout(self) -> float:
        return 10.0

    def get_display_summary(self) -> str:
        return "管理 TODO 任务列表"

    async def execute(self, **kwargs) -> ToolResult:
        action = self._require_str(kwargs, "action", "action")
        if action not in _VALID_ACTIONS:
            return ToolResult.input_error(
                f"非法 action={action}, 可选: {', '.join(sorted(_VALID_ACTIONS))}",
                param="action",
            )

        # 当前 session_id 从 contextvar 取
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
                return ToolResult.internal_error(f"创建任务失败: {e}")
            return ToolResult.ok(
                output=f"✓ 已创建任务 #{task.id}: {task.subject}",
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
                return ToolResult.ok("当前会话没有任务", data={"tasks": [], "count": 0})
            lines = [f"任务列表（{len(tasks)} 个）:"]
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
            return ToolResult.input_error("task_id 必填且必须是整数", param="task_id")

        # ---- get ----
        if action == "get":
            task = task_store.get(task_id)
            if task is None:
                return ToolResult.not_found_error(f"任务 #{task_id} 不存在")
            lines = [
                f"任务 #{task.id}",
                f"  状态: {task.status}",
                f"  标题: {task.subject}",
            ]
            if task.active_form:
                lines.append(f"  进行时: {task.active_form}")
            if task.description:
                lines.append(f"  描述: {task.description}")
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
                return ToolResult.not_found_error(f"任务 #{task_id} 不存在")
            return ToolResult.ok(
                output=f"✓ 已更新任务 #{task_id}: status={task.status} subject={task.subject}",
                data=task.to_dict(),
            )

        # ---- delete ----
        if action == "delete":
            ok = task_store.delete(task_id)
            if not ok:
                return ToolResult.not_found_error(f"任务 #{task_id} 不存在")
            return ToolResult.ok(output=f"✓ 已删除任务 #{task_id}", data={"id": task_id})

        return ToolResult.input_error(f"未实现的 action: {action}")
