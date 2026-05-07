"""
run_skill 工具 — LLM 可调用以执行声明式 Skill

Skill 是预定义的任务模板（Markdown + YAML frontmatter），
比纯 prompt 更结构化，比硬编码更灵活。

LLM 看到此工具时，description 会动态列出所有已注册的 skills，
方便 LLM 选择合适的 skill。
"""

from typing import Any, Dict, Optional

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


class RunSkillTool(BaseTool):
    concurrency_class = "exclusive"

    """运行 Skill 工具"""

    @property
    def name(self) -> str:
        return "run_skill"

    def get_description(self, context=None) -> str:
        """动态描述：列出当前已加载的 skills"""
        from arh.skills.loader import skill_loader
        skills = skill_loader.all_skills()
        if not skills:
            return "运行声明式 Skill（当前没有可用的 Skill）"

        lines = [
            "运行声明式 Skill 处理复杂任务。Skill 是预定义的任务模板，会自动调用合适的工具并返回结构化结果。",
            "",
            "可用的 Skills：",
        ]
        for name, skill in skills.items():
            lines.append(f"- **{name}**: {skill.description}")
        lines.append("")
        lines.append("调用时提供 skill 名称和对应的参数。")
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
                    "description": "要运行的 skill 名称",
                    "enum": skill_names if skill_names else ["<未加载任何 skill>"],
                },
                "parameters": {
                    "type": "object",
                    "description": "skill 的参数字典，键值对形式。参数要求见各 skill 的说明。",
                    "additionalProperties": True,
                },
            },
            "required": ["name"],
        }

    def is_read_only(self) -> bool:
        return False

    def get_timeout(self) -> float:
        return 400.0  # skill 通常涉及多轮工具，放宽

    def get_display_summary(self) -> str:
        return "运行声明式 Skill"

    async def execute(self, **kwargs) -> ToolResult:
        skill_name = self._require_str(kwargs, "name", "skill 名称")
        parameters = kwargs.get("parameters") or {}
        if not isinstance(parameters, dict):
            return ToolResult.input_error("parameters 必须是字典", param="parameters")

        # 获取 skill
        from arh.skills.loader import skill_loader
        skill = skill_loader.get(skill_name)
        if skill is None:
            available = ", ".join(skill_loader.list_skills()) or "无"
            return ToolResult.not_found_error(
                f"Skill '{skill_name}' 未注册。可用: {available}"
            )

        # 获取当前 runtime
        from arh.runtime.current import get_current_runtime, get_current_session
        runtime = get_current_runtime()
        if runtime is None:
            return ToolResult.internal_error("未能获取当前 AgentRuntime 上下文")
        session = get_current_session()

        # 执行
        from arh.skills.base import SkillExecutor
        executor = SkillExecutor(skill)
        try:
            logger.info(f"[run_skill] 执行 skill={skill_name} params_keys={list(parameters.keys())}")
            response = await executor.execute(
                params=parameters,
                runtime=runtime,
                parent_session=session,
            )
        except ValueError as e:
            return ToolResult.input_error(str(e))
        except Exception as e:
            logger.error(f"[run_skill] 执行失败: {e}", exc_info=True)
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
