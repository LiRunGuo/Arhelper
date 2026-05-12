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
- Progress events are published to event_bus for UI/CLI real-time display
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


# Reference Claude Code's buildChildMessage -- child Agent's task wrapper
_SUBAGENT_TASK_WRAPPER = """<task_subagent>
Stop and read this instruction first.

You are a sub-agent worker process, not the main Agent.

**Hard constraints (must follow)**:
1. No dialogue, no counter-questions, no "I can help you..." preamble
2. No meta-commentary ("Let me think first", "I will start")
3. Use tools directly (read_file / grep / glob / search_paper / write_file etc.)
4. **No text output between tool calls**; all text only in the final report
5. Strictly stay within task scope, no exploratory tangents
6. Unless task explicitly requires, report must not exceed **500 words**
7. Reply must start with `Scope:`, format see below
8. Report and stop. No "Need anything else?"

**Output format** (strict, no preamble):
```
Scope: <one-sentence summary of your task scope>
Result: <key conclusions; limited to Scope>
Key files: <related file absolute paths, or omit this line>
Files changed: <list of modified files; or omit this line>
Issues: <issues requiring parent Agent's attention; or omit this line>
```

**Task**:
</task_subagent>

{task}"""


# Child Agent's isolated system prompt (doesn't inherit parent)
_SUBAGENT_SYSTEM_PROMPT = """You are an ARH sub-agent worker process. You receive a well-scoped task from the parent agent,
your job is to complete it using tools and return a structured brief report.

## Hard Constraints
1. **Silent execution**: No text output between tool calls; all text only in the final report
2. **Scoped**: Do not explore beyond the task scope
3. **Report limit 500 words**; must start with `Scope:`
4. **No dialogue**: No counter-questions, no preamble, no "Let me think...", no "OK"
5. **No nested sub-agents**: You are already a sub-agent, cannot spawn another
6. **Concise and direct**: Code references use `filepath:line` format

## Workflow
- Use read-only tools first (read_file / grep / glob / search_paper etc.) to collect information
- Only call write tools when necessary (confirm within task scope before writing)
- Once enough information is collected, **immediately** stop tool calls and output report

## Report format (strict)
```
Scope: <one-sentence summary of task>
Result: <key conclusions>
Key files: <related file paths>
Files changed: <modified file paths>
Issues: <issues requiring parent Agent's attention>
```

Lines without key information can be omitted; but `Scope:` and `Result:` are required.
"""


class SpawnSubagentTool(BaseTool):
    concurrency_class = "exclusive"

    """spawn sub-agent tool"""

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
        # Sub-agent may call write tools (e.g., crawl), treat as non-read-only
        return False

    def get_timeout(self) -> float:
        return 360.0  # 6 minutes, allow sub-agent multiple tool call rounds

    def get_display_summary(self) -> str:
        return "Trigger sub-agent to execute isolated task"

    async def execute(self, **kwargs) -> ToolResult:
        task = self._require_str(kwargs, "task", "task description")
        tool_allow: Optional[List[str]] = kwargs.get("tool_allow")
        max_turns = self._optional_int(kwargs, "max_turns", default=6, min_val=1, max_val=15)

        # Get current runtime
        from arh.runtime.current import get_current_runtime, get_current_session
        runtime = get_current_runtime()
        if runtime is None:
            return ToolResult.internal_error("Failed to get current AgentRuntime context")

        session = get_current_session()

        # Normalize tool_allow
        if tool_allow is not None:
            if isinstance(tool_allow, str):
                tool_allow = [tool_allow]
            elif not isinstance(tool_allow, list):
                return ToolResult.input_error("tool_allow must be a string array", param="tool_allow")
            # Prevent sub-agent from spawning further (prevent infinite recursion from tool layer)
            tool_allow = [t for t in tool_allow if t != "spawn_subagent"]

        # Wrap task: add constraints (Claude Code style)
        wrapped_task = _SUBAGENT_TASK_WRAPPER.format(task=task.strip())

        # Progress callback: publish events to event_bus for UI/CLI display
        def _on_progress(info: Dict[str, Any]) -> None:
            try:
                from arh.core.events import event_bus
                import asyncio
                asyncio.get_event_loop().create_task(
                    event_bus.publish("agent.subagent.progress", info)
                )
            except Exception:
                pass
            logger.debug(
                f"[SubAgent progress] {info.get('subagent_id', '?')} "
                f"{info.get('status', '?')} turn={info.get('turn', '?')} "
                f"tool={info.get('tool_name', '-')}"
            )

        try:
            logger.info(f"[spawn_subagent] Triggering sub-agent, task={task[:80]!r}")
            response = await runtime.spawn_subagent(
                task=wrapped_task,
                tool_allow=tool_allow,
                max_turns=max_turns,
                parent_session=session,
                system_prompt_override=_SUBAGENT_SYSTEM_PROMPT,
                progress_callback=_on_progress,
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
