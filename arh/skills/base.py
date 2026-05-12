"""
Skill 数据模型 + 执行器
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Skill:
    """Skill 声明对象

    解析自 Markdown 文件的 YAML frontmatter + 正文。

    Attributes:
        name: skill 唯一标识
        description: skill 功能描述
        version: 版本号
        tools: 本 skill 可用的工具白名单
        parameters: 入参定义（JSON Schema 子集），例如:
            {"topic": {"type": "string", "description": "...", "required": true}}
        max_turns: 最大工具调用轮数
        use_subagent: 是否在子 Agent 中执行（隔离污染）
        prompt_template: Markdown 正文，作为 system prompt 模板（支持 {param} 插值）
        file_path: skill 源文件路径
    """
    name: str
    description: str = ""
    version: str = "1.0"
    tools: List[str] = field(default_factory=list)
    parameters: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    max_turns: int = 10
    use_subagent: bool = False
    prompt_template: str = ""
    file_path: str = ""

    def render_prompt(self, params: Dict[str, Any]) -> str:
        """把参数插值到 prompt 模板

        使用安全的逐参数替换，避免 str.format() 与 Markdown 中的
        花括号冲突（如 Python 代码示例 {key: value}）。

        Args:
            params: 运行时参数字典

        Returns:
            渲染后的 prompt
        """
        result = self.prompt_template
        for key, value in params.items():
            placeholder = "{" + key + "}"
            if placeholder in result:
                result = result.replace(placeholder, str(value))
        return result

    def validate_params(self, params: Dict[str, Any]) -> Optional[str]:
        """检查必填参数

        Returns:
            错误信息，None 表示通过
        """
        for key, spec in self.parameters.items():
            if spec.get("required") and key not in params:
                return f"缺少必填参数: {key}"
            if key in params:
                # 枚举检查
                if "enum" in spec:
                    val = params[key]
                    if val not in spec["enum"]:
                        return f"参数 {key} 的值 '{val}' 不在允许列表 {spec['enum']}"
        return None

    def fill_defaults(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """补全默认值"""
        filled = dict(params)
        for key, spec in self.parameters.items():
            if key not in filled and "default" in spec:
                filled[key] = spec["default"]
        return filled


class SkillExecutor:
    """Skill 执行器

    把 Skill 的声明式定义转为一次具体的 Runtime 调用。
    可以直接在当前 Runtime 中执行，也可以 spawn 一个 SubAgent 执行。
    """

    def __init__(self, skill: Skill):
        self.skill = skill

    async def execute(
        self,
        params: Dict[str, Any],
        runtime: Any,
        parent_session: Any = None,
    ) -> Any:
        """执行 Skill

        Args:
            params: 运行时参数
            runtime: 调用 skill 的 AgentRuntime（用于 spawn subagent）
            parent_session: 父会话信息

        Returns:
            AgentResponse（若 use_subagent=True）或 str（直接返回 prompt 渲染结果让上层用）
        """
        # 校验参数
        err = self.skill.validate_params(params)
        if err:
            raise ValueError(err)

        # 补默认值
        params = self.skill.fill_defaults(params)

        # Render prompt as sub-agent's task
        task_prompt = self.skill.render_prompt(params)

        # Skill uses SubAgent for execution by default (isolates context pollution)
        # If use_subagent is False, return the rendered prompt directly for the caller
        # to use as a user message
        if self.skill.use_subagent:
            response = await runtime.spawn_subagent(
                task=task_prompt,
                tool_allow=self.skill.tools if self.skill.tools else None,
                max_turns=self.skill.max_turns,
                parent_session=parent_session,
            )
            return response
