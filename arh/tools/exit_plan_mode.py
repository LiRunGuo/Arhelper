"""
exit_plan_mode tool — Agent 提交计划，申请进入executemode

参考 Claude Code 's ExitPlanMode、OpenClaw 's同名tool。

工作流：
1. Agent in plan mode下用 read-only tool调研、用 task_manage(create) column出步骤
2. Agent call exit_plan_mode(summary=...)，传入完整计划摘要
3. 此tool触发 ApprovalGate 弹审批
4. 用户confirm后，PermissionMode 切to非 PLAN mode
5. 此后 Agent 才能调write性tool
"""

from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "Submit execution plan and request to enter execute mode.\n"
    "**When to use**: After you have used task_manage(create) to list complete steps and gathered sufficient info using read-only tools, call this tool before executing any write operations (write_file/edit_file/exec/crawl).\n"
    "**Parameters**:\n"
    "- summary: A concise plan description telling the user what you intend to do (the user will review and approve)\n"
    "**Result**: After user approval, enters execute mode and you can call write tools.\n"
)


class ExitPlanModeTool(BaseTool):
    concurrency_class = "exclusive"

    @property
    def name(self) -> str:
        return "exit_plan_mode"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "summary": {
                    "type": "string",
                    "description": "Execution plan summary (user will review and approve, please list key steps clearly)",
                },
            },
            "required": ["summary"],
        }

    def is_read_only(self) -> bool:
        return True  # 此tool本身只isstatus切换

    def get_timeout(self) -> float:
        return 120.0  # 给用户审批留time

    def get_display_summary(self) -> str:
        return "提交计划申请execute"

    async def execute(self, **kwargs) -> ToolResult:
        summary = self._require_str(kwargs, "summary", "summary")

        # 取 session_id（用于 PermissionMode 切换）
        session_id = ""
        try:
            from arh.runtime.current import get_current_session
            sess = get_current_session()
            session_id = getattr(sess, "session_id", "") or ""
        except Exception:
            pass

        # 仅in Plan mode下需要申请 exit
        from arh.runtime.permission_mode import (
            get_state, PermissionMode, exit_plan_with_approval,
        )
        if session_id:
            pstate = get_state(session_id)
            if pstate.mode != PermissionMode.PLAN:
                return ToolResult.ok(
                    f"when前not处于 Plan mode（mode={pstate.mode.value}），无需再次提交计划。"
                )

        # call ApprovalGate
        from arh.runtime.approval import approval_gate, ApprovalRequest, ApprovalDecision
        req = ApprovalRequest(
            operation="exit_plan_mode",
            description=f"isnot批准 Agent 进入executemode并execute以下计划？\n\n{summary}",
            payload={"summary": summary},
            risk_level="high",
            allow_always_supported=False,  # plan 申请not提供"永久允许"
        )

        if approval_gate._callback is None:
            # 无审批回调时降级：自动批准（开发环境）
            logger.warning("ApprovalGate 无回调，自动批准计划")
            approved = True
        else:
            try:
                ret = await approval_gate._callback(req)
                # 兼容新枚举with老 bool
                if isinstance(ret, bool):
                    approved = ret
                else:
                    approved = ret != ApprovalDecision.DENY
            except Exception as e:
                logger.error(f"审批回调exception: {e}", exc_info=True)
                return ToolResult.internal_error(f"审批回调exception: {e}")

        if not approved:
            return ToolResult.auth_error("用户拒绝execute计划，请调整方案后重新提交")

        # 切换 PermissionMode（PLAN -> 之前's mode，并记录 plan summary 供 PlanModeExit 事件read）
        if session_id:
            try:
                exit_plan_with_approval(session_id, summary=summary)
            except Exception as e:
                logger.debug(f"PermissionMode 切换failed: {e}")

        logger.info(f"[PlanMode] 计划已审批通ed，进入 EXECUTE mode: {summary[:80]}")

        return ToolResult.ok(
            output=f"✓ Plan approved, entering execution mode. You can now use write tools.",
            data={"plan_summary": summary, "state": "execute"},
        )
