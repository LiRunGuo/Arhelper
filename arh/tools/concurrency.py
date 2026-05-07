"""
工具并发分级

参考 Claude Code StreamingToolExecutor 的三级分类：
- READ_ONLY: 纯读取（read_file/grep/glob），可完全并发
- PARALLEL_SAFE: 无副作用但调外部服务（search_paper/web_fetch），可并发
- EXCLUSIVE: 有副作用（write_file/edit_file/exec），必须串行

执行策略：
1. 批量收集所有 READ_ONLY + PARALLEL_SAFE → asyncio.gather 一起执行
2. EXCLUSIVE 按调用顺序逐个执行
3. 结果按 tool_call_id 配对返回（保持 LLM 期望的顺序）
"""

import asyncio
from enum import Enum
from typing import Any, Callable, Dict, List, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


class ConcurrencyClass(str, Enum):
    READ_ONLY = "read_only"        # 完全只读
    PARALLEL_SAFE = "parallel_safe" # 无副作用但调外部
    EXCLUSIVE = "exclusive"          # 有副作用，必须串行


async def execute_with_concurrency(
    tool_calls: List[Any],
    single_executor: Callable,
    get_class: Callable = None,
) -> Dict[str, Any]:
    """三级并发执行工具调用

    Args:
        tool_calls: ToolCall 列表
        single_executor: async (ToolCall) → ToolResult 的单次执行函数
        get_class: (ToolCall) → ConcurrencyClass 的分类函数

    Returns:
        {tc_id: ToolResult}
    """
    results_map: Dict[str, Any] = {}

    # 分组
    parallel_calls = []
    exclusive_calls = []

    for tc in tool_calls:
        cls = get_class(tc) if get_class else ConcurrencyClass.EXCLUSIVE
        if cls in (ConcurrencyClass.READ_ONLY, ConcurrencyClass.PARALLEL_SAFE):
            parallel_calls.append(tc)
        else:
            exclusive_calls.append(tc)

    # 并发执行
    if parallel_calls:
        logger.debug(f"[Concurrency] 并发执行 {len(parallel_calls)} 个工具")
        tasks = [single_executor(tc) for tc in parallel_calls]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for tc, r in zip(parallel_calls, results):
            if isinstance(r, Exception):
                from arh.tools.base import ToolResult
                results_map[tc.id] = ToolResult.internal_error(str(r))
            else:
                results_map[tc.id] = r

    # 串行执行 exclusive
    if exclusive_calls:
        logger.debug(f"[Concurrency] 串行执行 {len(exclusive_calls)} 个 exclusive 工具")
        for tc in exclusive_calls:
            results_map[tc.id] = await single_executor(tc)

    return results_map


def get_tool_concurrency_class(tool: Any) -> ConcurrencyClass:
    """从工具实例上读取 concurrency_class 属性

    子类可覆盖 concurrency_class 属性；未覆盖时用 is_read_only() 推断：
    - is_read_only=True → PARALLEL_SAFE（默认把只读工具视为并发安全）
    - is_read_only=False → EXCLUSIVE
    """
    if tool is None:
        return ConcurrencyClass.EXCLUSIVE
    cls = getattr(tool, "concurrency_class", None)
    if cls is not None:
        # 兼容 str 或 enum
        if isinstance(cls, str):
            try:
                return ConcurrencyClass(cls)
            except ValueError:
                pass
        elif isinstance(cls, ConcurrencyClass):
            return cls
    # 推断
    try:
        if tool.is_read_only():
            return ConcurrencyClass.PARALLEL_SAFE
    except Exception:
        pass
    return ConcurrencyClass.EXCLUSIVE
