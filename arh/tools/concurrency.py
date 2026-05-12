"""
Tool concurrency scheduling

References Claude Code StreamingToolExecutor's three-level classification:
- READ_ONLY: pure read (read_file/grep/glob), fully concurrent
- PARALLEL_SAFE: no side-effects but calls external services (search_paper/web_fetch), concurrent
- EXCLUSIVE: has side-effects (write_file/edit_file/exec), requires serial execution

Execution strategy — partition scheduling:
Instead of two flat groups (all parallel then all exclusive), split tool_calls into
ordered partitions that preserve the original call sequence:

  Input: [read_file(A), read_file(B), write_file(C), read_file(D)]
  Partitions: [[A,B] parallel] → [[C] exclusive] → [[D] parallel]

This ensures write_file(C) runs before read_file(D), which the flat-group approach
would violate by running D in parallel with A,B before C.
"""

import asyncio
from enum import Enum
from typing import Any, Callable, Dict, List, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


class ConcurrencyClass(str, Enum):
    READ_ONLY = "read_only"        # Pure read-only
    PARALLEL_SAFE = "parallel_safe" # No side-effects but calls external services
    EXCLUSIVE = "exclusive"          # Has side-effects, requires serial execution


def build_partitions(
    tool_calls: List[Any],
    get_class: Callable = None,
) -> List[Tuple[str, List[Any]]]:
    """Build ordered partitions preserving original tool call sequence.

    Adjacent calls with the same concurrency category (PARALLEL or EXCLUSIVE)
    are grouped into one partition. The partition type is either "parallel"
    (for READ_ONLY + PARALLEL_SAFE) or "exclusive" (for EXCLUSIVE).

    Args:
        tool_calls: List of ToolCall objects
        get_class: (ToolCall) -> ConcurrencyClass classifier function

    Returns:
        List of (partition_type, [tool_calls]) tuples where partition_type
        is "parallel" or "exclusive".
    """
    if not tool_calls:
        return []

    partitions: List[Tuple[str, List[Any]]] = []
    current_type: str = ""
    current_calls: List[Any] = []

    for tc in tool_calls:
        cls = get_class(tc) if get_class else ConcurrencyClass.EXCLUSIVE
        tc_type = "parallel" if cls in (ConcurrencyClass.READ_ONLY, ConcurrencyClass.PARALLEL_SAFE) else "exclusive"

        if tc_type != current_type:
            if current_calls:
                partitions.append((current_type, current_calls))
            current_type = tc_type
            current_calls = [tc]
        else:
            current_calls.append(tc)

    if current_calls:
        partitions.append((current_type, current_calls))

    return partitions


DEFAULT_MAX_CONCURRENCY = 8


async def execute_with_concurrency(
    tool_calls: List[Any],
    single_executor: Callable,
    get_class: Callable = None,
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
) -> Dict[str, Any]:
    """Execute tool calls with partition scheduling and concurrency limit

    Args:
        tool_calls: ToolCall list
        single_executor: async (ToolCall) -> ToolResult single execution function
        get_class: (ToolCall) -> ConcurrencyClass classifier function
        max_concurrency: Maximum number of parallel tool executions (default 8)

    Returns:
        {tc_id: ToolResult}
    """
    results_map: Dict[str, Any] = {}

    partitions = build_partitions(tool_calls, get_class)

    for p_type, p_calls in partitions:
        if p_type == "parallel":
            logger.debug(f"[Concurrency] parallel execute {len(p_calls)} tool(s)")
            semaphore = asyncio.Semaphore(max_concurrency)

            async def _run_with_sem(tc, _sem=semaphore):
                async with _sem:
                    return await single_executor(tc)

            tasks = [_run_with_sem(tc) for tc in p_calls]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for tc, r in zip(p_calls, results):
                if isinstance(r, Exception):
                    from arh.tools.base import ToolResult
                    results_map[tc.id] = ToolResult.internal_error(str(r))
                else:
                    results_map[tc.id] = r
        else:
            logger.debug(f"[Concurrency] serial execute {len(p_calls)} exclusive tool(s)")
            for tc in p_calls:
                results_map[tc.id] = await single_executor(tc)

    return results_map


def get_tool_concurrency_class(tool: Any) -> ConcurrencyClass:
    """Read concurrency_class attribute from tool instance

    Subclasses can override concurrency_class attribute; when not overridden, infer from is_read_only():
    - is_read_only=True -> PARALLEL_SAFE (default: treat read-only tools as concurrent-safe)
    - is_read_only=False -> EXCLUSIVE
    """
    if tool is None:
        return ConcurrencyClass.EXCLUSIVE
    cls = getattr(tool, "concurrency_class", None)
    if cls is not None:
        # Compatible with str or enum
        if isinstance(cls, str):
            try:
                return ConcurrencyClass(cls)
            except ValueError:
                pass
        elif isinstance(cls, ConcurrencyClass):
            return cls
    # Infer
    try:
        if tool.is_read_only():
            return ConcurrencyClass.PARALLEL_SAFE
    except Exception:
        pass
    return ConcurrencyClass.EXCLUSIVE
