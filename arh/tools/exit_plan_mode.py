"""
exit_plan_mode 工具 — Agent 提交计划，申请进入执行模式

参考 Claude Code 的 ExitPlanMode、OpenClaw 的同名工具。

工作流：
1. Agent 在 plan 模式下用 read-only 工具调研、用 task_manage(create) 列出步骤
2. Agent 调用 exit_plan_mode(summary=...)，传入完整计划摘要
3. 此工具触发 ApprovalGate 弹审批
4. 用户确认后，PlanModeGate 切到 EXECUTE 模式
5. 此后 Agent 才能调写入性工具
"""

from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "提交执行计划并申请进入执行模式。\n"
    "**使用时机**：当你已经用 task_manage(create) 列出完整步骤、用调研类工具收集了足够信息后，"
    "在执行任何写入性操作（write_file/edit_file/exec/crawl）之前必须先调用此工具。\n"
    "**参数**：\n"
    "- summary: 一段简明的计划描述，告诉用户你打算做什么（用户会看到并审批）\n"
    "**结果**：用户审批通过后进入执行模式，可以调用写入工具。"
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
                    "description": "执行计划摘要（用户看到并审批，请用清晰中文，列出关键步骤）",
                },
            },
            "required": ["summary"],
        }

    def is_read_only(self) -> bool:
        return True  # 此工具本身只是状态切换

    def get_timeout(self) -> float:
        return 120.0  # 给用户审批留时间

    def get_display_summary(self) -> str:
        return "提交计划申请执行"

    async def execute(self, **kwargs) -> ToolResult:
        summary = self._require_str(kwargs, "summary", "计划摘要")

        # 取 session_id（用于 PermissionMode 切换）
        session_id = ""
        try:
            from arh.runtime.current import get_current_session
            sess = get_current_session()
            session_id = getattr(sess, "session_id", "") or ""
        except Exception:
            pass

        # 新：PermissionMode 层 —— 只有 plan 模式下才需要申请 exit
        try:
            from arh.runtime.permission_mode import (
                get_state, PermissionMode, exit_plan_with_approval,
            )
            if session_id:
                pstate = get_state(session_id)
                if pstate.mode != PermissionMode.PLAN:
                    return ToolResult.ok(
                        f"当前不处于 Plan 模式（mode={pstate.mode.value}），无需再次提交计划。"
                    )
        except Exception:
            pass

        # 旧 PlanModeGate 兼容
        from arh.runtime.plan_mode import get_current_plan_gate
        gate = get_current_plan_gate()
        if gate is not None and gate.is_execute_mode():
            return ToolResult.ok("已经处于执行模式，无需再次提交计划")

        # 调用 ApprovalGate
        from arh.runtime.approval import approval_gate, ApprovalRequest, ApprovalDecision
        req = ApprovalRequest(
            operation="exit_plan_mode",
            description=f"是否批准 Agent 进入执行模式并执行以下计划？\n\n{summary}",
            payload={"summary": summary},
            risk_level="high",
            allow_always_supported=False,  # plan 申请不提供"永久允许"
        )

        if approval_gate._callback is None:
            # 无审批回调时降级：自动批准（开发环境）
            logger.warning("ApprovalGate 无回调，自动批准计划")
            approved = True
        else:
            try:
                ret = await approval_gate._callback(req)
                # 兼容新枚举与老 bool
                if isinstance(ret, bool):
                    approved = ret
                else:
                    approved = ret != ApprovalDecision.DENY
            except Exception as e:
                logger.error(f"审批回调异常: {e}", exc_info=True)
                return ToolResult.internal_error(f"审批回调异常: {e}")

        if not approved:
            return ToolResult.auth_error("用户拒绝执行计划，请调整方案后重新提交")

        # 新：切换 PermissionMode
        if session_id:
            try:
                exit_plan_with_approval(session_id, summary=summary)
            except Exception as e:
                logger.debug(f"PermissionMode 切换失败（兼容模式继续）: {e}")

        # 旧 gate 兼容
        if gate is not None:
            gate.approve_plan(summary=summary)

        logger.info(f"[PlanMode] 计划已审批通过，进入 EXECUTE 模式: {summary[:80]}")

        # 修正 3：标记 session 级已批准（同 session 20 分钟内免重复审批）
        try:
            from arh.runtime.plan_mode import mark_session_approved
            if session_id:
                mark_session_approved(session_id, summary)
                logger.debug(f"[PlanMode] session 级已批准: {session_id}")
        except Exception as e:
            logger.debug(f"session 级标记失败: {e}")

        return ToolResult.ok(
            output=f"✓ 计划已批准，进入执行模式。可以开始执行写入性工具。",
            data={"plan_summary": summary, "state": "execute"},
        )
