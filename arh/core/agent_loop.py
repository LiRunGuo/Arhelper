"""
Agent Loop -- Tool call loop

References Claude Code's query() async generator + state machine,
Nanobot's AgentRunner loop,
OpenHarness' run_query() while loop,

Implements the core pattern: LLM call -> tool_call detection -> tool execution -> result feedback -> loop.

Key design:
- while loop: continue looping when LLM returns tool_calls, end with plain text response
- max_turns limit: prevent infinite loops
- Concurrent tool execution: read-only tools can run concurrently (ref: Claude Code partitioned execution)
- Auto-compact check: auto-compress context when token limit is exceeded
- Message history management: maintain complete tool_call/tool_result pairs

API:
- run_stream(): recommended usage, async generator yielding StreamEvent for real-time progress display
- run(): compatibility interface, calls run_stream internally, collects final result into AgentLoopResult
"""

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, AsyncIterator, Callable, Dict, List, Optional

from arh.core.logger import get_logger
from arh.core.stream_events import (
    StreamEvent, StreamStart, StreamEnd,
    LLMCallStart, LLMCallEnd,
    ToolCallStart, ToolCallComplete, ToolCallError,
    TurnStart, TurnEnd,
    TextComplete, ErrorEvent,
)
from arh.llm.base import BaseLLMProvider, LLMResponse, ToolCall
from arh.tools.base import ToolInputError, ToolResult
from arh.tools.registry import ToolRegistry

logger = get_logger(__name__)


@dataclass
class AgentLoopResult:
    """Agent Loop execution result"""

    content: str = ""
    tool_calls_made: int = 0
    total_tokens: int = 0
    turns: int = 0
    messages: List[Dict[str, Any]] = field(default_factory=list)


class AgentLoop:
    """Tool call loop

    Implements the core pattern: LLM call -> tool_call detection -> tool execution -> result feedback -> loop.

    Usage:
        loop = AgentLoop(provider=provider, tool_registry=registry)
        result = await loop.run(messages=messages, max_turns=5)
    """

    def __init__(
        self,
        provider: BaseLLMProvider,
        tool_registry: Optional[ToolRegistry] = None,
        max_turns: int = 30,
        compact_callback: Optional[Callable] = None,
        llm_retries: int = 2,
        llm_retry_delay: float = 3.0,
        budget_warn_ratio: float = 0.7,
    ):
        """
        Args:
            provider: LLM provider instance
            tool_registry: Tool registry
            max_turns: Maximum loop iterations
            compact_callback: Auto-compact callback, receives messages and returns compressed messages
            llm_retries: LLM call retry count (for transient errors like timeout)
            llm_retry_delay: Retry interval in seconds
        """
        self.provider = provider
        self.tool_registry = tool_registry
        self.max_turns = max_turns
        self.compact_callback = compact_callback
        self.llm_retries = llm_retries
        self.llm_retry_delay = llm_retry_delay
        self.budget_warn_ratio = budget_warn_ratio

    async def run(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        max_turns: Optional[int] = None,
        system_prompt: Optional[str] = None,
    ) -> AgentLoopResult:
        """Execute Agent Loop (compatibility interface, internally uses run_stream)

        Returns:
            AgentLoopResult execution result
        """
        result = AgentLoopResult()
        async for event in self.run_stream(
            messages=messages,
            tools=tools,
            max_turns=max_turns,
            system_prompt=system_prompt,
        ):
            # Extract final state from event stream
            if isinstance(event, StreamEnd):
                result.turns = event.total_turns
                result.tool_calls_made = event.total_tool_calls
                result.total_tokens = event.total_tokens
            elif isinstance(event, TextComplete) and event.is_final:
                result.content = event.text
        # messages are maintained inside run_stream, exposed via self._last_messages
        result.messages = getattr(self, "_last_messages", [])
        return result

    async def run_stream(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        max_turns: Optional[int] = None,
        system_prompt: Optional[str] = None,
        session_id: str = "",
        runtime_id: str = "",
        user_query: str = "",
    ) -> AsyncIterator[StreamEvent]:
        """Execute Agent Loop (streaming API, yields StreamEvent)

        References OpenHarness, Claude Code's async generator pattern.
        Every step (LLM call, tool execution, turn switching) yields events,
        allowing Gateway/CLI to render in real-time.

        Args:
            messages: Conversation message list
            tools: Function calling format tool schemas
            max_turns: Maximum loop iterations
            system_prompt: System prompt
            session_id / runtime_id / user_query: Only used for event annotation, optional

        Yields:
            StreamEvent subclasses
        """
        max_turns = max_turns or self.max_turns
        max_tool_calls = max_turns * 3  # Hard ceiling: total tool calls must not exceed max_turns * 3

        # Build message list
        working_messages = list(messages)
        if system_prompt and (not working_messages or working_messages[0].get("role") != "system"):
            working_messages.insert(0, {"role": "system", "content": system_prompt})

        tool_schemas = tools
        if tool_schemas is None and self.tool_registry:
            tool_schemas = self.tool_registry.to_api_schemas()

        # StreamStart
        yield StreamStart(
            session_id=session_id, runtime_id=runtime_id,
            user_query=user_query[:200],
        )

        total_tokens = 0
        total_tool_calls = 0
        total_turns = 0
        final_content = ""
        success = True
        last_response = None

        budget_warned = False
        for turn in range(max_turns):
            total_turns = turn + 1

            # TurnBudget warning: insert system message when threshold reached to prompt LLM to wrap up
            if not budget_warned and total_turns >= int(max_turns * self.budget_warn_ratio):
                remaining = max_turns - total_turns + 1
                warning_msg = {
                    "role": "system",
                    "content": (
                        f"Budget warning: you have used {total_turns}/{max_turns} turns, only {remaining} remaining. "
                        f"Please wrap up immediately: 1) finish the most critical remaining step; "
                        f"2) mark remaining tasks as completed or deleted via task_manage; "
                        f"3) provide a final response. Do not start new research or long chains of tool calls."
                    ),
                }
                working_messages.append(warning_msg)
                logger.warning(f"[TurnBudget] {total_turns}/{max_turns} turns, wrap-up prompt inserted")
                budget_warned = True

            # Phase O: Abort check
            try:
                from arh.runtime.abort import get_current_scope
                scope = get_current_scope()
                if scope is not None and scope.is_aborted:
                    from arh.core.stream_events import AbortEvent
                    yield AbortEvent(reason=scope.reason or "Aborted")
                    self._last_messages = working_messages
                    yield StreamEnd(
                        total_turns=total_turns, total_tool_calls=total_tool_calls,
                        total_tokens=total_tokens, success=False,
                    )
                    return
            except ImportError:
                pass

            # /steer injection: user injects new guidance between turns via commands
            if session_id:
                try:
                    from arh.runtime.interaction_buffer import consume_steer
                    steer_msgs = consume_steer(session_id)
                    for sm in steer_msgs:
                        working_messages.append({
                            "role": "system",
                            "content": f"[User /steer injection]: {sm}",
                        })
                        logger.info(f"[Steer] Injected user instruction: {sm[:80]}")
                except Exception:
                    pass

            yield TurnStart(turn=total_turns)

            # Auto-compact check
            if self.compact_callback:
                try:
                    working_messages = await self.compact_callback(working_messages)
                except Exception as e:
                    logger.warning(f"compact_callback failed: {e}")

            # Call LLM (with retry)
            yield LLMCallStart(
                model=getattr(self.provider, "model", ""),
                turn=total_turns,
                message_count=len(working_messages),
            )
            llm_t0 = time.time()
            llm_response = None

            for attempt in range(1, self.llm_retries + 2):
                try:
                    llm_response = await self.provider.chat(
                        messages=working_messages,
                        tools=tool_schemas if tool_schemas else None,
                    )
                    break
                except PermissionError as e:
                    yield ErrorEvent(message=f"LLM authentication failed: {e}", stage="llm_call")
                    yield StreamEnd(
                        total_turns=total_turns, total_tool_calls=total_tool_calls,
                        total_tokens=total_tokens, success=False,
                    )
                    self._last_messages = working_messages
                    return
                except Exception as e:
                    # P1.2+P1.4: Use classifier + exponential backoff + Retry-After
                    from arh.llm.error_classifier import (
                        classify_error, is_retryable, get_retry_delay,
                        extract_retry_after, ErrorKind,
                    )
                    kind = classify_error(e)
                    retryable = is_retryable(kind) and attempt <= self.llm_retries

                    if not retryable:
                        # Retries exhausted -- try fallback model
                        if attempt > self.llm_retries:
                            switched = await self._try_fallback_provider(kind)
                            if switched:
                                # Model switch successful -- reset attempt and retry (max 1 time)
                                logger.warning(
                                    f"[Fallback] Retries exhausted, switched to fallback model, retrying immediately"
                                )
                                try:
                                    llm_response = await self.provider.chat(
                                        messages=working_messages,
                                        tools=tool_schemas if tool_schemas else None,
                                    )
                                    break
                                except Exception as e2:
                                    logger.error(f"[Fallback] Still failed after switch: {e2}")
                                    # Continue fallthrough to ErrorEvent

                        logger.error(
                            f"Agent Loop LLM call failed [{kind.value}]: {e}",
                            exc_info=True,
                        )
                        yield ErrorEvent(
                            message=f"LLM call failed ({kind.value}): {e}",
                            stage="llm_call",
                        )
                        yield StreamEnd(
                            total_turns=total_turns, total_tool_calls=total_tool_calls,
                            total_tokens=total_tokens, success=False,
                        )
                        self._last_messages = working_messages
                        return

                    # Compute delay: prefer Retry-After, otherwise exponential backoff + jitter
                    retry_after = extract_retry_after(e)
                    delay = get_retry_delay(kind, attempt - 1, retry_after_seconds=retry_after)
                    logger.warning(
                        f"LLM call failed [{kind.value}] attempt={attempt}/"
                        f"{self.llm_retries + 1}, retry in {delay:.1f}s: {str(e)[:200]}"
                    )
                    await asyncio.sleep(delay)

            llm_duration = int((time.time() - llm_t0) * 1000)
            total_tokens += llm_response.usage.get("total_tokens", 0)
            last_response = llm_response

            yield LLMCallEnd(
                turn=total_turns,
                tokens=llm_response.usage.get("total_tokens", 0),
                duration_ms=llm_duration,
                has_tool_calls=llm_response.has_tool_calls,
            )

            # Build assistant message
            assistant_msg: Dict[str, Any] = {"role": "assistant"}
            if llm_response.content:
                assistant_msg["content"] = llm_response.content
            if llm_response.has_tool_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.name, "arguments": tc.arguments},
                    }
                    for tc in llm_response.tool_calls
                ]
            if "content" not in assistant_msg:
                assistant_msg["content"] = None
            working_messages.append(assistant_msg)

            # No tool calls -> end loop
            if not llm_response.has_tool_calls:
                final_content = llm_response.content or ""
                yield TextComplete(text=final_content, is_final=True)
                yield TurnEnd(turn=total_turns, tool_calls_in_turn=0)
                logger.debug(f"Agent Loop ended: {total_turns} turns, {total_tool_calls} tool calls")
                self._last_messages = working_messages
                yield StreamEnd(
                    total_turns=total_turns,
                    total_tool_calls=total_tool_calls,
                    total_tokens=total_tokens,
                    success=True,
                )
                return

            # Has tool calls -> execute tools (streaming)
            tool_calls_in_turn = len(llm_response.tool_calls)
            total_tool_calls += tool_calls_in_turn

            # Hard ceiling: total tool calls
            if total_tool_calls > max_tool_calls:
                logger.warning(f"Agent Loop reached max tool calls {max_tool_calls}, forcing end")
                # Convert this tool call to text response
                tool_names = [tc.name for tc in llm_response.tool_calls]
                final_content = (
                    f"Reached maximum tool call limit ({max_tool_calls} calls). "
                    f"Tools intended to call: {', '.join(tool_names)}"
                )
                yield TextComplete(text=final_content, is_final=True)
                self._last_messages = working_messages
                yield StreamEnd(
                    total_turns=total_turns,
                    total_tool_calls=total_tool_calls,
                    total_tokens=total_tokens,
                    success=False,
                )
                return

            logger.info(f"LLM requested {tool_calls_in_turn} tool(s)")

            tool_results: Dict[str, ToolResult] = {}
            async for ev_or_result in self._execute_tools_stream(llm_response.tool_calls):
                if isinstance(ev_or_result, StreamEvent):
                    yield ev_or_result
                else:
                    # Final return: (tc_id, result) pair
                    tc_id, result = ev_or_result
                    tool_results[tc_id] = result

            # Append tool results to messages in original order
            for tc in llm_response.tool_calls:
                tr = tool_results.get(tc.id, ToolResult.internal_error("Not executed"))
                max_chars = getattr(tr, '_max_chars_for_content', 8000)
                working_messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": tr.to_message_content(max_chars=max_chars),
                })

            yield TurnEnd(turn=total_turns, tool_calls_in_turn=tool_calls_in_turn)

        # Reached max turns
        final_content = (
            last_response.content if last_response and last_response.content
            else f"Reached maximum tool call turn limit ({max_turns} turns)"
        )
        yield TextComplete(text=final_content, is_final=True)
        logger.warning(f"Agent Loop reached max turns {max_turns}")
        self._last_messages = working_messages
        yield StreamEnd(
            total_turns=total_turns,
            total_tool_calls=total_tool_calls,
            total_tokens=total_tokens,
            success=False,
        )

    async def _execute_tools(self, tool_calls: List[ToolCall]) -> List[ToolResult]:
        """Execute tool calls with concurrency support (compatibility interface, non-streaming)

        Read-only tools can run concurrently, write tools execute serially.
        """
        if not self.tool_registry:
            return [ToolResult(error="Tool registry not initialized", is_error=True)] * len(tool_calls)

        # Classify: read-only vs write
        read_only_calls = []
        write_calls = []

        for tc in tool_calls:
            tool = self.tool_registry.get_tool(tc.name)
            if tool and tool.is_read_only():
                read_only_calls.append(tc)
            else:
                write_calls.append(tc)

        results_map: Dict[str, ToolResult] = {}

        # Concurrently execute read-only tools
        if read_only_calls:
            tasks = [self._execute_single(tc) for tc in read_only_calls]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for tc, r in zip(read_only_calls, results):
                if isinstance(r, Exception):
                    results_map[tc.id] = ToolResult(error=str(r), is_error=True)
                else:
                    results_map[tc.id] = r

        # Serially execute write tools
        for tc in write_calls:
            results_map[tc.id] = await self._execute_single(tc)

        # Return in original order
        return [results_map.get(tc.id, ToolResult(error="Not executed", is_error=True)) for tc in tool_calls]

    async def _execute_tools_stream(self, tool_calls: List[ToolCall]) -> AsyncIterator:
        """Streaming tool execution: emit ToolCallStart first, execute parallel/serial, then emit
        ToolCallComplete/Error, and finally yield (tc_id, ToolResult) tuples for the caller to collect.

        Strategy (Phase N three-level concurrency):
        - read_only + parallel_safe run together concurrently
        - exclusive runs serially
        """
        if not self.tool_registry:
            for tc in tool_calls:
                err = ToolResult.internal_error("Tool registry not initialized")
                yield ToolCallError(tool_call_id=tc.id, tool_name=tc.name, error="Tool registry not initialized")
                yield (tc.id, err)
            return

        # Emit all ToolCallStart first
        for tc in tool_calls:
            tool = self.tool_registry.get_tool(tc.name)
            args = tc.parse_arguments()
            summary = tool.get_display_summary() if tool else ""
            yield ToolCallStart(
                tool_call_id=tc.id,
                tool_name=tc.name,
                args=args,
                summary=summary,
            )

        # Phase N: Group by concurrency_class
        from arh.tools.concurrency import (
            get_tool_concurrency_class, ConcurrencyClass,
        )

        parallel_calls = []
        exclusive_calls = []
        for tc in tool_calls:
            tool = self.tool_registry.get_tool(tc.name)
            cls = get_tool_concurrency_class(tool)
            if cls == ConcurrencyClass.EXCLUSIVE:
                exclusive_calls.append(tc)
            else:
                parallel_calls.append(tc)

        results_map: Dict[str, ToolResult] = {}
        timing_map: Dict[str, float] = {}
        # Capture old file content before execution (for diff display)
        old_content_map: Dict[str, Optional[str]] = {}
        filename_map: Dict[str, str] = {}
        for tc in tool_calls:
            if tc.name in ("write_file", "edit_file"):
                try:
                    args = {}
                    if isinstance(tc.arguments, str):
                        import json
                        args = json.loads(tc.arguments)
                    elif isinstance(tc.arguments, dict):
                        args = tc.arguments
                    filepath = args.get("path", "")
                    filename_map[tc.id] = filepath
                    if filepath:
                        import os
                        if os.path.exists(filepath):
                            with open(filepath, "r", encoding="utf-8", errors="replace") as f:
                                old_content_map[tc.id] = f.read()
                        else:
                            old_content_map[tc.id] = None  # New file
                except Exception:
                    old_content_map[tc.id] = None

        # Concurrent execution (read_only + parallel_safe)
        if parallel_calls:
            t0_map = {tc.id: time.time() for tc in parallel_calls}
            tasks = [self._execute_single(tc) for tc in parallel_calls]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for tc, r in zip(parallel_calls, results):
                if isinstance(r, Exception):
                    results_map[tc.id] = ToolResult.internal_error(str(r))
                else:
                    results_map[tc.id] = r
                timing_map[tc.id] = time.time() - t0_map[tc.id]

        # Serial execution of exclusive tools
        for tc in exclusive_calls:
            t0 = time.time()
            results_map[tc.id] = await self._execute_single(tc)
            timing_map[tc.id] = time.time() - t0

        # Emit completion events + final (id, result) pairs
        for tc in tool_calls:
            r = results_map.get(tc.id, ToolResult.internal_error("Not executed"))
            duration_ms = int(timing_map.get(tc.id, 0) * 1000)
            if r.is_error:
                yield ToolCallError(
                    tool_call_id=tc.id, tool_name=tc.name,
                    error=r.error or "", error_category=r.error_category,
                    duration_ms=duration_ms,
                )
            else:
                preview = (r.output or "")[:200].replace("\n", " ")

                # Capture diff data for file editing tools
                old_content = None
                new_content = None
                filename = filename_map.get(tc.id, "")
                if tc.id in old_content_map:
                    old_content = old_content_map.get(tc.id)
                    try:
                        import os
                        if filename and os.path.exists(filename):
                            with open(filename, "r", encoding="utf-8", errors="replace") as f:
                                new_content = f.read()
                    except Exception:
                        pass

                yield ToolCallComplete(
                    tool_call_id=tc.id, tool_name=tc.name,
                    output_preview=preview, duration_ms=duration_ms,
                    old_content=old_content, new_content=new_content,
                    filename=filename,
                )
            yield (tc.id, r)

    async def _execute_single(self, tool_call: ToolCall) -> ToolResult:
        """Execute a single tool call

        Supports:
        - PermissionMode check (write tools intercepted in plan mode; accept_edits/yolo skip approval)
        - Pre-approval: approval wait time does not count toward tool.get_timeout() (fixes 600s timeout bug)
        - ToolInputError capture -> converted to input_error result
        - Tool timeout -> asyncio.wait_for
        - Result size truncation -> get_max_result_chars
        - Real-time events: publish via event_bus agent.tool_call.start / agent.tool_call.end
        """
        if not self.tool_registry:
            return ToolResult.internal_error("Tool registry not initialized")

        tool = self.tool_registry.get_tool(tool_call.name)
        if not tool:
            return ToolResult.not_found_error(f"Tool '{tool_call.name}' not registered")

        # 1) PermissionMode check (new): write tools intercepted in plan mode
        session_id = ""
        try:
            from arh.runtime.permission_mode import (
                get_current_state, PermissionMode,
            )
            pstate = get_current_state()
            if pstate is not None and tool.requires_plan() and not pstate.can_call_write_tool():
                logger.warning(
                    f"[PermissionMode=plan] Tool {tool_call.name} intercepted in plan mode"
                )
                return ToolResult.auth_error(
                    f"Tool '{tool_call.name}' is a write operation, currently in Plan mode. "
                    f"Please: 1) Use task_manage(create) to decompose steps; 2) Call exit_plan_mode(summary=...) "
                    f"to submit a complete plan for approval. Read-only tools (read_file / grep / glob / search_paper / web_search) are available in Plan mode."
                )
        except ImportError:
            pass

        args = tool_call.parse_arguments()
        logger.info(f"Executing tool: {tool_call.name}, args: {json.dumps(args, ensure_ascii=False)[:200]}")

        # 3) Pre-approval (outside wait_for) -- fixes "approval wait killed by 600s timeout" bug
        # Currently applies to exec tool; other write tools controlled by PermissionMode
        if tool_call.name == "exec":
            try:
                # Get current session_id for rule matching & YOLO determination
                try:
                    from arh.runtime.current import get_current_session
                    cur_sess = get_current_session()
                    session_id = getattr(cur_sess, "session_id", "") or ""
                except Exception:
                    session_id = ""

                command = args.get("command", "")
                workdir = args.get("workdir", "") or ""
                if not workdir:
                    # Fallback: use process cwd so approval panel can show actual working directory
                    import os as _os
                    workdir = _os.getcwd()
                if command:
                    from arh.runtime.approval import approval_gate
                    allowed, reason = await approval_gate.check_exec(
                        command=command,
                        workdir=workdir,
                        session_id=session_id,
                    )
                    if not allowed:
                        logger.warning(f"[exec] Rejected: {command[:80]} ({reason})")
                        return ToolResult.auth_error(reason)
            except Exception as e:
                logger.error(f"[approval] Approval stage exception: {e}", exc_info=True)
                return ToolResult.auth_error(f"Approval stage exception: {e}")

        # Publish tool call start event (for UI/CLI real-time display)
        from arh.core.events import event_bus
        try:
            await event_bus.publish("agent.tool_call.start", {
                "name": tool_call.name,
                "args": args,
                "summary": tool.get_display_summary(),
            })
        except Exception:
            pass

        timeout = 0
        try:
            timeout = tool.get_timeout()
            if timeout > 0:
                result = await asyncio.wait_for(tool.execute(**args), timeout=timeout)
            else:
                result = await tool.execute(**args)
        except asyncio.TimeoutError:
            logger.warning(f"Tool {tool_call.name} execution timed out ({timeout}s)")
            result = ToolResult.network_error(
                f"Tool {tool_call.name} execution timed out ({timeout}s). "
                f"For long-running commands use background=true (for exec tools) or split the task."
            )
        except ToolInputError as e:
            logger.warning(f"Tool {tool_call.name} argument error: {e}")
            result = ToolResult.input_error(str(e), param=e.param)
        except Exception as e:
            logger.error(f"Tool {tool_call.name} execution failed: {e}", exc_info=True)
            result = ToolResult.internal_error(str(e))

        # Publish tool call end event
        try:
            await event_bus.publish("agent.tool_call.end", {
                "name": tool_call.name,
                "is_error": result.is_error,
                "error_category": result.error_category,
                "output_preview": (result.output or result.error or "")[:200],
            })
        except Exception:
            pass

        # Result size truncation
        max_chars = tool.get_max_result_chars()
        result._max_chars_for_content = max_chars
        return result

    async def _try_fallback_provider(self, error_kind) -> bool:
        """Try switching to fallback provider/model (ref: hermes /model switch)

        When error_kind is rate_limit / overloaded / server_error:
        Find the next candidate from config.llm.fallback.fallback_models list, replace self.provider

        Returns:
            True: switch succeeded; False: no fallback or switch failed
        """
        try:
            from arh.core.config import get_config
            from arh.llm.registry import llm_registry
            from arh.llm.error_classifier import ErrorKind
        except ImportError:
            return False

        # Only attempt switch for these error types
        if error_kind not in (
            ErrorKind.RATE_LIMIT, ErrorKind.OVERLOADED,
            ErrorKind.SERVER_ERROR, ErrorKind.CONTEXT_OVERFLOW,
        ):
            return False

        try:
            cfg = get_config()
            fb_cfg = getattr(cfg.llm, "fallback", None)
            if fb_cfg is None or not getattr(fb_cfg, "enabled", False):
                return False
            fallback_models = list(getattr(fb_cfg, "fallback_models", []) or [])
            if not fallback_models:
                return False
        except Exception:
            return False

        # Construct new provider
        cur_model = getattr(self.provider, "model", "")
        # Skip the one currently in use
        for cand in fallback_models:
            if cand == cur_model:
                continue
            # Format "provider/model" or plain model name (default: same provider)
            if "/" in cand:
                # e.g.: openai/gpt-4 / qwen/qwen-plus
                prov_name, model_name = cand.split("/", 1)
            else:
                prov_name = cfg.llm.provider
                model_name = cand

            provider_cls = llm_registry.get(prov_name)
            if provider_cls is None:
                continue
            try:
                new_cfg = cfg.llm.model_dump()
                new_cfg["provider"] = prov_name
                new_cfg["model"] = model_name
                new_provider = provider_cls(new_cfg)
                old_model = cur_model
                self.provider = new_provider
                logger.warning(
                    f"[Fallback] Switched model: {old_model} -> {model_name} "
                    f"(provider={prov_name}) due to {error_kind.value}"
                )
                return True
            except Exception as e:
                logger.debug(f"[Fallback] Candidate {cand} construction failed: {e}")
                continue
        return False

    @staticmethod
    def _is_retryable_error(error: Exception) -> bool:
        """Determine if an LLM error is retryable

        Retryable: timeout, connection error, 429 rate limit, 503 overload, 500/502 server error,
                   upstream proxy returned incomplete response (missing choices / NoneType)
        Non-retryable: 401 auth, 400 bad request, 404 model not found
        """
        error_str = str(error).lower()
        error_type = type(error).__name__

        # Timeout and connection errors
        if any(kw in error_str for kw in ("timeout", "timed out", "connection", "connecttimeout")):
            return True
        if "timeout" in error_type.lower() or "connect" in error_type.lower():
            return True

        # HTTP status codes
        if "429" in error_str:  # Rate limit
            return True
        if "503" in error_str or "overloaded" in error_str:  # Overloaded
            return True
        if "500" in error_str or "502" in error_str:  # Server error
            return True

        # Upstream proxy returned incomplete response (P0 urgent fix supplement)
        if any(kw in error_str for kw in (
            "nonetype", "subscriptable",
            "choices is empty", "choices missing",
            "invalid response",
            "returned none", "model_dump",
        )):
            return True

        return False
