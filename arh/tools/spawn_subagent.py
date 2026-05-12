"""
spawn_subagent tool - LLM can call to trigger child Agent for isolated subtasks

Reference Claude Code's forkSubagent + OpenClaw's Master-Slave Agent orchestration:
Parent Agent can delegate deep tasks (e.g., comparing multiple papers, in-depth analysis of a problem)
to a child Agent executing in an isolated context, avoiding pollution of parent Agent's context window.

Use cases:
- Subtask requires multiple tool calls, but parent Agent only cares about final conclusion, not intermediate process
- Parent Agent wants to restrict child task to specific tools only
- Parent Agent wants to limit child task execution depth/time

Limitations:
- Maximum depth 2 layers (guaranteed by SubAgentManager)
- Child Agent has independent system prompt (strong constraint, doesn't inherit parent)
- Child Agent cannot access parent conversation, only task description as input
"""

from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)

_DESC = (
    "Trigger a sub-agent to execute isolated subtask. Suitable for deep tasks requiring multiple tool calls "
    "(e.g., comparative analysis, in-depth research), avoiding accumulation of intermediate processes "
    "in parent Agent's context. Sub-agent has strong constraints: only return structured results, "
    "no conversation, no follow-up questions, silent tool calls. Optionally restrict sub-agent's available tools."
)


# 参考 Claude Code 's buildChildMessage——子 Agent 's task 包裹
_SUBAGENT_TASK_WRAPPER = """<task_subagent>
停下，先读这条说明。

你is一个子 Agent 工作process，notis主 Agent。

**硬约束（required遵守）**：
1. not要对话、not要反问、not要"我可以帮您..."这class前奏
2. not要output meta 评论（"让我先想想"、"我将start"）
3. 直接用tool干活（read_file / grep / glob / search_paper / write_file 等）
4. **toolcall之间not要output文本**；所有文本只in最终 report 里
5. 严格控制intask范围内，not要延伸调研
6. 除非task明确要求，report not超ed **500 字**
7. 回复required以 `Scope:` 开头，format见下方
8. 报告完就停。not要问"还需要什么"

**outputformat**（严格照抄，无前言）：
```
Scope: <一句话复述你'stask范围>
Result: <关key结论；限定in Scope 内>
Key files: <相关file绝对path，若无则省略整row>
Files changed: <修改ed'sfilecolumntable；若无则省略整row>
Issues: <需要父 Agent 注意's问题；若无则省略整row>
```

**task**：
</task_subagent>

{task}"""


# 子 Agent 'sisolated system prompt（not继承父）
_SUBAGENT_SYSTEM_PROMPT = """你is ARH 's子 Agent 工作process。你from父 Agent 那里收to一个范围明确'stask，
你's职责is用tool把它complete，然后return一份结构化's简短报告。

## 硬约束
1. **静默execute**：toolcall之间not要output任何文字；所有文字只出现in最终 report 中
2. **限定范围**：not要做task之外's探索
3. **报告限 500 字**；required以 `Scope:` 开头
4. **not对话**：not反问用户、not写前言、not写 "让我思考..."、not写"好's"
5. **not再 spawn 子 Agent**：你ed经is子 Agent，not能再嵌套
6. **简洁直接**：代码引用用 `filepath:row号` format

## 工作方式
- 先用只读tool（read_file / grep / glob / search_paper 等）收集info
- 必要时才callwritetool（write前confirmintask范围内）
- info收够 **立刻** stoptoolcall，按formatoutput report

## 报告format（严格）
```
Scope: <一句话复述task>
Result: <关key结论>
Key files: <相关filepath>
Files changed: <修改'sfilepath>
Issues: <需要父 Agent 关注's问题>
```

没有关keyinfo's那几row可以省略；但 `Scope:` and `Result:` required有。
"""


class SpawnSubagentTool(BaseTool):
    concurrency_class = "exclusive"

    """spawn 子 Agent tool"""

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
                    "description": "Task description for the sub-agent to complete. Be as clear and specific as possible, as the sub-agent does not have the parent agent's conversation history.",
                },
                "tool_allow": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of tool names the sub-agent is allowed to use (optional). If not set, inherits parent agent's tool permissions.",
                },
                "max_turns": {
                    "type": "integer",
                    "description": "Maximum number of tool call rounds for sub-agent, default 6",
                },
            },
            "required": ["task"],
        }

    def is_read_only(self) -> bool:
        # 子 Agent 可能call写tool（如 crawl），整体视为非只读
        return False

    def get_timeout(self) -> float:
        return 360.0  # 6 分钟，允许子 Agent 多轮toolcall

    def get_display_summary(self) -> str:
        return "触发子 Agent execute隔离task"

    async def execute(self, **kwargs) -> ToolResult:
        task = self._require_str(kwargs, "task", "taskdescription")
        tool_allow: Optional[List[str]] = kwargs.get("tool_allow")
        max_turns = self._optional_int(kwargs, "max_turns", default=6, min_val=1, max_val=15)

        # getwhen前 runtime
        from arh.runtime.current import get_current_runtime, get_current_session
        runtime = get_current_runtime()
        if runtime is None:
            return ToolResult.internal_error("未能getwhen前 AgentRuntime 上下文")

        session = get_current_session()

        # 规范化 tool_allow
        if tool_allow is not None:
            if isinstance(tool_allow, str):
                tool_allow = [tool_allow]
            elif not isinstance(tool_allow, list):
                return ToolResult.input_error("tool_allow requiredisstringarray", param="tool_allow")
            # 防止子 Agent 再 spawn（防止无限递归fromtool层加一道保险）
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
            logger.error(f"[spawn_subagent] failed: {e}", exc_info=True)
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
