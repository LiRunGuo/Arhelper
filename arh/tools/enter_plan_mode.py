"""
enter_plan_mode 工具 — LLM 主动进入 Plan 模式

参考 Claude Code 的 EnterPlanMode 设计：
- 默认情况下 ARH 处于 DEFAULT 模式（LLM 可直接调工具，仅 exec 等敏感工具需审批）
- 当 LLM 判断任务复杂、需要先讨论清楚再执行时，主动调用此工具进入 Plan 模式
- 进入 Plan 后，所有写入类工具（write_file/edit_file/exec/crawl）都会被拦截
- LLM 必须用只读工具 + task_manage(create) 把方案捋清楚，然后调 exit_plan_mode(summary=...) 申请出 plan

使用时机（写在工具描述里让 LLM 理解）：
- 任务会创建/修改 5+ 个文件 / 影响核心架构 / 需要用户确认方向时 → 主动进入 Plan
- 简单单文件修改、查询、单一命令执行 → 不要进 Plan
"""

from typing import Any, Dict

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "主动进入 Plan 模式，表示当前任务需要先和用户对齐方案再执行。\n"
    "**何时使用**：\n"
    "- 任务将涉及 5+ 文件修改 / 架构级改动 / 需要用户先确认方向时\n"
    "- 用户请求不够明确，需要先给出方案让用户确认\n"
    "- 不确定方案是否符合用户期望时\n"
    "**不要用于**：\n"
    "- 简单问答 / 单文件小修改 / 查询类任务（直接做就行，不用进 Plan）\n"
    "**参数**：\n"
    "- reason: 简短解释为什么进入 Plan（告诉用户你为什么想先讨论）\n"
    "**进入 Plan 后的规则**：\n"
    "1. 只能调用只读工具（read_file / grep / glob / search_paper / web_search 等）\n"
    "2. 用 task_manage(create) 列出具体步骤\n"
    "3. 整理好完整方案后调 exit_plan_mode(summary=...) 向用户申请出 plan\n"
    "4. 用户批准后才能执行写入类工具"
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
                    "description": "进入 Plan 模式的简短理由（告诉用户你为什么要先讨论方案）",
                },
            },
            "required": ["reason"],
        }

    def is_read_only(self) -> bool:
        return True  # 只是切换状态，不修改文件

    def requires_plan(self) -> bool:
        # 此工具本身不受 plan 模式限制
        return False

    def get_timeout(self) -> float:
        return 5.0

    def get_display_summary(self) -> str:
        return "进入 Plan 模式"

    async def execute(self, **kwargs) -> ToolResult:
        reason = self._require_str(kwargs, "reason", "进入 plan 的理由")

        session_id = ""
        try:
            from arh.runtime.current import get_current_session
            sess = get_current_session()
            session_id = getattr(sess, "session_id", "") or ""
        except Exception:
            pass

        if not session_id:
            return ToolResult.internal_error("无法获取当前 session_id，PermissionMode 切换失败")

        try:
            from arh.runtime.permission_mode import (
                enter_plan, get_state, PermissionMode,
            )
            st = get_state(session_id)
            if st.mode == PermissionMode.PLAN:
                return ToolResult.ok(
                    f"已经处于 Plan 模式，继续用只读工具收集信息，然后调 exit_plan_mode 申请出 plan。"
                )
            enter_plan(session_id, reason=reason)
        except Exception as e:
            return ToolResult.internal_error(f"切换 Plan 模式失败: {e}")

        logger.info(f"[PermissionMode] session={session_id} 由 LLM 主动进入 Plan 模式，原因: {reason[:80]}")
        return ToolResult.ok(
            output=(
                f"✓ 已进入 Plan 模式。\n"
                f"原因：{reason}\n\n"
                f"接下来请：\n"
                f"1) 用只读工具（read_file/grep/glob/search_paper/web_search 等）收集信息\n"
                f"2) 用 task_manage(create) 列出具体执行步骤\n"
                f"3) 方案清晰后调 exit_plan_mode(summary=...) 向用户申请批准"
            ),
            data={"mode": "plan", "reason": reason},
        )
