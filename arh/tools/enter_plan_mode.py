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
    "主动进入 Plan mode，table示when前task需要先and用户align方案再execute。\n"
    "**何时使用**：\n"
    "- task将涉及 5+ file修改 / 架构级改动 / 需要用户先confirm方向时\n"
    "- 用户requestnot够明确，需要先给出方案让用户confirm\n"
    "- not确定方案isnot符合用户期望时\n"
    "**not要用于**：\n"
    "- 简单问答 / 单file小修改 / 查询classtask（直接做就row，not用进 Plan）\n"
    "**parameter**：\n"
    "- reason: 简短解释为什么进入 Plan（告诉用户你为什么想先讨论）\n"
    "**进入 Plan 后's规则**：\n"
    "1. 只能call只读tool（read_file / grep / glob / search_paper / web_search 等）\n"
    "2. 用 task_manage(create) column出具体步骤\n"
    "3. 整理好完整方案后调 exit_plan_mode(summary=...) 向用户申请出 plan\n"
    "4. 用户批准后才能executewriteclasstool"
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
                    "description": "进入 Plan mode's简短理由（告诉用户你为什么要先讨论方案）",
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
        reason = self._require_str(kwargs, "reason", "进入 plan 's理由")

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
                f"✓ 已进入 Plan mode。\n"
                f"原因：{reason}\n\n"
                f"接下来请：\n"
                f"1) 用只读tool（read_file/grep/glob/search_paper/web_search 等）收集info\n"
                f"2) 用 task_manage(create) column出具体execute步骤\n"
                f"3) 方案清晰后调 exit_plan_mode(summary=...) 向用户申请批准"
            ),
            data={"mode": "plan", "reason": reason},
        )
