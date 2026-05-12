"""
SubAgent Manager -- In-process lightweight isolation

References OpenClaw's Master-Slave Agent orchestration,
supporting AgentRuntime spawning child Agents to execute isolated tasks.

Design points (Python simplified version):
- Child Agent is an isolated AgentRuntime instance, sharing LLM provider and ToolRegistry
- Child Agent disables PreDispatchHook by default (task is structured instruction, no NLU short-circuit needed)
- Restrict child Agent's tool permissions via tool_allow/tool_deny
- Prevent infinite recursion via max_depth=2
- Support timeout cancellation via asyncio.wait_for
- Progress callback: parent agent receives turn-level updates during sub-agent execution

SubAgent does not do cross-process isolation (too heavy), only asyncio task-level isolation.
"""

import asyncio
import uuid
from typing import Any, Callable, Dict, List, Optional

from arh.core.logger import get_logger
from arh.gateway.base import UnifiedMessage
from arh.gateway.session_store import SessionInfo
from arh.runtime.agent_runtime import AgentRuntime
from arh.runtime.request import AgentRequest, AgentResponse

logger = get_logger(__name__)

DEFAULT_MAX_DEPTH = 2
DEFAULT_SUBAGENT_TIMEOUT = 300.0  # 5 minutes


class SubAgentError(Exception):
    """SubAgent-related error"""


class SubAgentManager:
    """SubAgent Manager

    Responsibilities:
    - spawn(): create child Runtime and run task
    - Depth limiting (prevent infinite recursion)
    - Timeout cancellation
    - Progress reporting via callback
    """

    def __init__(self, max_depth: int = DEFAULT_MAX_DEPTH):
        self.max_depth = max_depth

    async def spawn(
        self,
        parent_runtime: AgentRuntime,
        task: str,
        tool_allow: Optional[List[str]] = None,
        tool_deny: Optional[List[str]] = None,
        max_turns: int = 6,
        timeout: float = DEFAULT_SUBAGENT_TIMEOUT,
        persona_id: Optional[str] = None,
        parent_session: Optional[SessionInfo] = None,
        system_prompt_override: Optional[str] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> AgentResponse:
        """Spawn a child Agent to execute a task

        Args:
            parent_runtime: Parent Runtime
            task: Subtask description (will be used as child Agent's user message)
            tool_allow: Tool whitelist for child Agent
            tool_deny: Tool blacklist for child Agent
            max_turns: Maximum tool call rounds for child Agent
            timeout: Execution timeout in seconds
            persona_id: Child Agent's persona
            parent_session: Parent session info (for passing conversation_id)
            system_prompt_override: Isolated system prompt for child Agent (if provided, doesn't inherit parent)
            progress_callback: Optional callback invoked with progress dict on each turn.
                Dict keys: turn, total_turns, tool_calls_made, current_tool, status

        Returns:
            AgentResponse, reply field is child Agent's final result

        Raises:
            SubAgentError: Exceeded depth limit or other error
        """
        # Depth check
        if parent_runtime.depth >= self.max_depth:
            raise SubAgentError(
                f"SubAgent depth exceeded (current {parent_runtime.depth} >= max {self.max_depth})"
            )

        # Generate child Runtime ID
        sub_id = f"{parent_runtime.runtime_id}.sub-{uuid.uuid4().hex[:6]}"
        logger.info(f"[SubAgent] spawn subagent {sub_id} for task={task[:80]!r}")

        # Build child Runtime; disable PreDispatchHook by default
        # (SubAgent task is structured instruction, not raw user input,
        # shouldn't be short-circuited by NLU intent detection)
        sub_runtime = AgentRuntime(
            runtime_id=sub_id,
            max_turns=max_turns,
            tool_allow=tool_allow,
            tool_deny=tool_deny,
            parent_runtime=parent_runtime,
            memory_scope="isolated",
            predispatch_hooks=[],  # Disable all short-circuit hooks
        )

        # Build child Agent's request
        #   - Use parent session's channel/user_id (memory context consistency)
        #   - New chat_id (avoid polluting parent conversation)
        if parent_session is None:
            parent_session = SessionInfo(
                session_id=f"subagent:{sub_id}",
                channel="internal",
                user_id="subagent",
                chat_id=sub_id,
                conversation_id=None,
            )

        sub_session = SessionInfo(
            session_id=f"subagent:{sub_id}",
            channel=parent_session.channel,
            user_id=parent_session.user_id,
            chat_id=f"subagent:{sub_id}",
            conversation_id=None,  # Child Agent doesn't write to parent conversation
        )

        sub_message = UnifiedMessage(
            channel=parent_session.channel or "internal",
            user_id=parent_session.user_id or "subagent",
            chat_id=sub_session.chat_id,
            content=task,
            is_group=False,
        )

        sub_request = AgentRequest(
            message=sub_message,
            session=sub_session,
            tool_allow=tool_allow,
            max_turns=max_turns,
            persona_id=persona_id,
            system_prompt_override=system_prompt_override,
        )

        try:
            # Use dispatch_stream instead of execute to intercept progress events
            from arh.core.stream_events import (
                StreamEnd, TextComplete, TurnStart, TurnEnd,
                ToolCallStart, ToolCallComplete, ToolCallError, ErrorEvent,
            )

            final_text = ""
            last_stream_end: Optional[StreamEnd] = None
            last_error: Optional[str] = None
            current_turn = 0
            total_tool_calls = 0

            async with asyncio.timeout(timeout):
                async for ev in sub_runtime.dispatch_stream(sub_request):
                    if isinstance(ev, TurnStart):
                        current_turn = ev.turn
                        if progress_callback:
                            progress_callback({
                                "subagent_id": sub_id,
                                "status": "turn_start",
                                "turn": ev.turn,
                                "tool_calls_made": total_tool_calls,
                            })
                    elif isinstance(ev, ToolCallStart):
                        total_tool_calls += 1
                        if progress_callback:
                            progress_callback({
                                "subagent_id": sub_id,
                                "status": "tool_call",
                                "turn": current_turn,
                                "tool_name": ev.tool_name,
                                "tool_calls_made": total_tool_calls,
                            })
                    elif isinstance(ev, ToolCallComplete):
                        if progress_callback:
                            progress_callback({
                                "subagent_id": sub_id,
                                "status": "tool_complete",
                                "turn": current_turn,
                                "tool_name": ev.tool_name,
                                "duration_ms": ev.duration_ms,
                                "tool_calls_made": total_tool_calls,
                            })
                    elif isinstance(ev, ToolCallError):
                        if progress_callback:
                            progress_callback({
                                "subagent_id": sub_id,
                                "status": "tool_error",
                                "turn": current_turn,
                                "tool_name": ev.tool_name,
                                "error": ev.error,
                                "tool_calls_made": total_tool_calls,
                            })
                    elif isinstance(ev, TurnEnd):
                        if progress_callback:
                            progress_callback({
                                "subagent_id": sub_id,
                                "status": "turn_end",
                                "turn": ev.turn,
                                "tool_calls_in_turn": ev.tool_calls_in_turn,
                                "tool_calls_made": total_tool_calls,
                            })
                    elif isinstance(ev, TextComplete):
                        if ev.is_final:
                            final_text = ev.text
                    elif isinstance(ev, ErrorEvent):
                        last_error = ev.message
                    elif isinstance(ev, StreamEnd):
                        last_stream_end = ev

            if last_error and not final_text:
                response = AgentResponse.from_error(last_error)
            else:
                response = AgentResponse(
                    reply=final_text,
                    is_error=last_error is not None and not final_text,
                    error_message=last_error if not final_text else None,
                    tool_calls_made=last_stream_end.total_tool_calls if last_stream_end else total_tool_calls,
                    turns=last_stream_end.total_turns if last_stream_end else current_turn,
                )

            logger.info(
                f"[SubAgent] {sub_id} complete tool_calls={response.tool_calls_made} "
                f"turns={response.turns}"
            )
            return response

        except asyncio.TimeoutError:
            logger.warning(f"[SubAgent] {sub_id} timeout ({timeout}s)")
            return AgentResponse.from_error(f"SubAgent execution timeout ({timeout}s)")
        except Exception as e:
            logger.error(f"[SubAgent] {sub_id} execution failed: {e}", exc_info=True)
            return AgentResponse.from_error(str(e))


# Global instance
subagent_manager = SubAgentManager()
