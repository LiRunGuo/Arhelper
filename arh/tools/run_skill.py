"""
run_skill tool — LLM 可call以execute声明式 Skill

Skill is预定义'stask模板（Markdown + YAML frontmatter），
比纯 prompt 更结构化，比硬encoding更灵活。

LLM 看to此tool时，description 会dynamiccolumn出所有已注册's skills，
方便 LLM 选择合适's skill。
"""

from typing import Any, Dict, Optional

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


class RunSkillTool(BaseTool):
    concurrency_class = "exclusive"

    """run Skill tool"""

    @property
    def name(self) -> str:
        return "run_skill"

    def get_description(self, context=None) -> str:
        """dynamicdescription：column出when前已load's skills"""
        from arh.skills.loader import skill_loader
        skills = skill_loader.all_skills()
        if not skills:
            return "run声明式 Skill（when前没有可用's Skill）"

        lines = [
            "run声明式 Skill process复杂task。Skill is预定义'stask模板，会自动call合适'stool并return结构化结果。",
            "",
            "可用's Skills：",
        ]
        for name, skill in skills.items():
            lines.append(f"- **{name}**: {skill.description}")
        lines.append("")
        lines.append("call时提供 skill nameand对应'sparameter。")
        return "\n".join(lines)

    @property
    def input_schema(self) -> Dict[str, Any]:
        from arh.skills.loader import skill_loader
        skill_names = skill_loader.list_skills()
        return {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Skill name to run",
                    "enum": skill_names if skill_names else ["<未load任何 skill>"],
                },
                "parameters": {
                    "type": "object",
                    "description": "Skill parameters in key-value pair format. Parameter requirements see each skill's description.",
                    "additionalProperties": True,
                },
            },
            "required": ["name"],
        }

    def is_read_only(self) -> bool:
        return False

    def get_timeout(self) -> float:
        return 400.0  # skill 通常涉及多轮tool，放宽

    def get_display_summary(self) -> str:
        return "run声明式 Skill"

    async def execute(self, **kwargs) -> ToolResult:
        skill_name = self._require_str(kwargs, "name", "skill name")
        parameters = kwargs.get("parameters") or {}
        if not isinstance(parameters, dict):
            return ToolResult.input_error("parameters requiredisdict", param="parameters")

        # get skill
        from arh.skills.loader import skill_loader
        skill = skill_loader.get(skill_name)
        if skill is None:
            available = ", ".join(skill_loader.list_skills()) or "无"
            return ToolResult.not_found_error(
                f"Skill '{skill_name}' 未注册。可用: {available}"
            )

        # getwhen前 runtime
        from arh.runtime.current import get_current_runtime, get_current_session
        runtime = get_current_runtime()
        if runtime is None:
            return ToolResult.internal_error("未能getwhen前 AgentRuntime 上下文")
        session = get_current_session()

        # execute
        from arh.skills.base import SkillExecutor
        executor = SkillExecutor(skill)
        try:
            logger.info(f"[run_skill] execute skill={skill_name} params_keys={list(parameters.keys())}")
            response = await executor.execute(
                params=parameters,
                runtime=runtime,
                parent_session=session,
            )
        except ValueError as e:
            return ToolResult.input_error(str(e))
        except Exception as e:
            logger.error(f"[run_skill] executefailed: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))

        if response.is_error:
            return ToolResult.internal_error(response.error_message or response.reply)

        return ToolResult.ok(
            output=response.reply,
            data={
                "skill": skill_name,
                "tool_calls_made": response.tool_calls_made,
                "turns": response.turns,
            },
        )
