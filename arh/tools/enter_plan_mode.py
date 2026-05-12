"""
enter_plan_mode tool — LLM 主动进入 Plan mode

参考 Claude Code 's EnterPlanMode 设计：
- 默认情况下 ARH 处于 DEFAULT mode（LLM 可直接调tool，仅 exec 等敏感tool需审批）
- when LLM determinetask复杂、需要先讨论清楚再execute时，主动call此tool进入 Plan mode
- 进入 Plan 后，所有writeclasstool（write_file/edit_file/exec/crawl）都会被拦截
- LLM required用只读tool + task_manage(create) 把方案捋清楚，然后调 exit_plan_mode(summary=...) 申请出 plan

使用时机（写intooldescription里让 LLM 理解）：
- task会create/修改 5+ 个file / 影响核心架构 / 需要用户confirm方向时 → 主动进入 Plan
- 简单单file修改、查询、单一commandexecute → not要进 Plan
"""

from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "Actively enter Plan mode, indicating current task needs to align with user before execution.\n"
    "**When to use**:\n"
    "- Task will involve 5+ file modifications / architecture-level changes / need user to confirm direction first\n"
    "- User request is not clear enough, need to provide plan for user to confirm\n"
    "- Not sure if the plan meets user's expectations\n"
    "**Do NOT use for**:\n"
    "- Simple Q&A / single file minor changes / query-type tasks (just do it directly, no need for Plan)\n"
    "**Parameters**:\n"
    "- reason: briefly explain why entering Plan (tell user why you want to discuss first)\n"
    "**Rules after entering Plan**:\n"
    "1. Can only call read-only tools (read_file / grep / glob / search_paper / web_search, etc.)\n"
    "2. Use task_manage(create) to list specific steps\n"
    "3. After organizing complete plan, call exit_plan_mode(summary=...) to apply to user for exiting plan\n"
    "4. Can only execute write-class tools after user approves"
)


class EnterPlanModeTool(BaseTool):
    concurrency_class = "exclusive"

    @property
    def name(self) -> str:
        return "enter_plan_mode"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "reason": {
                    "type": "string",
                    "description": "Brief reason for entering Plan mode (tell user why you want to discuss the plan first)",
                },
            },
            "required": ["reason"],
        }

    def is_read_only(self) -> bool:
        return True  # 只is切换status，not修改file

    def requires_plan(self) -> bool:
        # 此tool本身not受 plan mode限制
        return False

    def get_timeout(self) -> float:
        return 5.0

    def get_display_summary(self) -> str:
        return "进入 Plan mode"

    async def execute(self, **kwargs) -> ToolResult:
        reason = self._require_str(kwargs, "reason", "reason")

        session_id = ""
        try:
            from arh.runtime.current import get_current_session
            sess = get_current_session()
            session_id = getattr(sess, "session_id", "") or ""
        except Exception:
            pass

        if not session_id:
            return ToolResult.internal_error("无法getwhen前 session_id，PermissionMode 切换failed")

        try:
            from arh.runtime.permission_mode import (
                enter_plan, get_state, PermissionMode,
            )
            st = get_state(session_id)
            if st.mode == PermissionMode.PLAN:
                return ToolResult.ok(
                    f"已经处于 Plan mode，continue用只读tool收集info，然后调 exit_plan_mode 申请出 plan。"
                )
            enter_plan(session_id, reason=reason)
        except Exception as e:
            return ToolResult.internal_error(f"切换 Plan modefailed: {e}")

        logger.info(f"[PermissionMode] session={session_id} 由 LLM 主动进入 Plan mode，原因: {reason[:80]}")
        return ToolResult.ok(
            output=(
                f"✓ Entered Plan mode.\n"
                f"Reason: {reason}\n\n"
                f"Next steps:\n"
                f"1) Use read-only tools (read_file/grep/glob/search_paper/web_search) to gather information\n"
                f"2) Use task_manage(create) to list specific execution steps\n"
                f"3) When the plan is clear, call exit_plan_mode(summary=...) to request user approval"
            ),
            data={"mode": "plan", "reason": reason},
        )
