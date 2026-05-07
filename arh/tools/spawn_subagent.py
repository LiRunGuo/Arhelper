"""
spawn_subagent 工具 — LLM 可调用以触发子 Agent 执行隔离子任务

参考 Claude Code 的 forkSubagent + OpenClaw 的 Master-Slave Agent 编排：
父 Agent 可以把深度任务（比如对比多篇论文、深入分析某个问题）
交给子 Agent 在独立上下文中执行，避免污染父 Agent 的 context window。

适用场景：
- 子任务需要调用多次工具，但父 Agent 不关心中间过程，只要最终结论
- 父 Agent 想限制子任务只能用特定工具
- 父 Agent 想限制子任务的执行深度/时间

限制：
- 最大深度 2 层（由 SubAgentManager 保证）
- 子 Agent 有独立的 system prompt（强约束，不继承父）
- 子 Agent 不能访问父 conversation，只有 task 描述作为输入
"""

from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)

_DESC = (
    "触发一个子 Agent 执行隔离子任务。适用于需要多步工具调用的深度任务（如对比分析、"
    "深度调研），避免在父 Agent 的 context 中堆积中间过程。子 Agent 有强约束：只返回结构化结果，"
    "不对话、不追问、静默调用工具。可选限定子 Agent 可用工具。"
)


# 参考 Claude Code 的 buildChildMessage——子 Agent 的 task 包裹
_SUBAGENT_TASK_WRAPPER = """<task_subagent>
停下，先读这条说明。

你是一个子 Agent 工作进程，不是主 Agent。

**硬约束（必须遵守）**：
1. 不要对话、不要反问、不要"我可以帮您..."这类前奏
2. 不要输出 meta 评论（"让我先想想"、"我将开始"）
3. 直接用工具干活（read_file / grep / glob / search_paper / write_file 等）
4. **工具调用之间不要输出文本**；所有文本只在最终 report 里
5. 严格控制在任务范围内，不要延伸调研
6. 除非任务明确要求，report 不超过 **500 字**
7. 回复必须以 `Scope:` 开头，格式见下方
8. 报告完就停。不要问"还需要什么"

**输出格式**（严格照抄，无前言）：
```
Scope: <一句话复述你的任务范围>
Result: <关键结论；限定在 Scope 内>
Key files: <相关文件绝对路径，若无则省略整行>
Files changed: <修改过的文件列表；若无则省略整行>
Issues: <需要父 Agent 注意的问题；若无则省略整行>
```

**任务**：
</task_subagent>

{task}"""


# 子 Agent 的独立 system prompt（不继承父）
_SUBAGENT_SYSTEM_PROMPT = """你是 ARH 的子 Agent 工作进程。你从父 Agent 那里收到一个范围明确的任务，
你的职责是用工具把它完成，然后返回一份结构化的简短报告。

## 硬约束
1. **静默执行**：工具调用之间不要输出任何文字；所有文字只出现在最终 report 中
2. **限定范围**：不要做任务之外的探索
3. **报告限 500 字**；必须以 `Scope:` 开头
4. **不对话**：不反问用户、不写前言、不写 "让我思考..."、不写"好的"
5. **不再 spawn 子 Agent**：你已经是子 Agent，不能再嵌套
6. **简洁直接**：代码引用用 `文件路径:行号` 格式

## 工作方式
- 先用只读工具（read_file / grep / glob / search_paper 等）收集信息
- 必要时才调用写入工具（写入前确认在任务范围内）
- 信息收够了 **立刻** 停止工具调用，按格式输出 report

## 报告格式（严格）
```
Scope: <一句话复述任务>
Result: <关键结论>
Key files: <相关文件路径>
Files changed: <修改的文件路径>
Issues: <需要父 Agent 关注的问题>
```

没有关键信息的那几行可以省略；但 `Scope:` 和 `Result:` 必须有。
"""


class SpawnSubagentTool(BaseTool):
    concurrency_class = "exclusive"

    """spawn 子 Agent 工具"""

    @property
    def name(self) -> str:
        return "spawn_subagent"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "子 Agent 要完成的任务描述。尽量清晰具体，因为子 Agent 没有父 Agent 的对话历史。",
                },
                "tool_allow": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "子 Agent 允许使用的工具名称列表（可选）。不设置则继承父 Agent 的工具访问权限。",
                },
                "max_turns": {
                    "type": "integer",
                    "description": "子 Agent 最大工具调用轮数，默认 6",
                },
            },
            "required": ["task"],
        }

    def is_read_only(self) -> bool:
        # 子 Agent 可能调用写工具（如 crawl），整体视为非只读
        return False

    def get_timeout(self) -> float:
        return 360.0  # 6 分钟，允许子 Agent 多轮工具调用

    def get_display_summary(self) -> str:
        return "触发子 Agent 执行隔离任务"

    async def execute(self, **kwargs) -> ToolResult:
        task = self._require_str(kwargs, "task", "任务描述")
        tool_allow: Optional[List[str]] = kwargs.get("tool_allow")
        max_turns = self._optional_int(kwargs, "max_turns", default=6, min_val=1, max_val=15)

        # 获取当前 runtime
        from arh.runtime.current import get_current_runtime, get_current_session
        runtime = get_current_runtime()
        if runtime is None:
            return ToolResult.internal_error("未能获取当前 AgentRuntime 上下文")

        session = get_current_session()

        # 规范化 tool_allow
        if tool_allow is not None:
            if isinstance(tool_allow, str):
                tool_allow = [tool_allow]
            elif not isinstance(tool_allow, list):
                return ToolResult.input_error("tool_allow 必须是字符串数组", param="tool_allow")
            # 防止子 Agent 再 spawn（防止无限递归从工具层加一道保险）
            tool_allow = [t for t in tool_allow if t != "spawn_subagent"]

        # 包裹 task：加强约束（Claude Code 风格）
        wrapped_task = _SUBAGENT_TASK_WRAPPER.format(task=task.strip())

        try:
            logger.info(f"[spawn_subagent] 触发子 Agent, task={task[:80]!r}")
            response = await runtime.spawn_subagent(
                task=wrapped_task,
                tool_allow=tool_allow,
                max_turns=max_turns,
                parent_session=session,
                system_prompt_override=_SUBAGENT_SYSTEM_PROMPT,
            )
        except Exception as e:
            logger.error(f"[spawn_subagent] 失败: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))

        if response.is_error:
            return ToolResult.internal_error(response.error_message or response.reply)

        return ToolResult.ok(
            output=response.reply,
            data={
                "tool_calls_made": response.tool_calls_made,
                "turns": response.turns,
                "depth": runtime.depth + 1,
            },
        )
