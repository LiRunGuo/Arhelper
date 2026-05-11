"""
Agent Loop — 工具调用循环

参考 Claude Code 的 query() async generator + state machine、
Nanobot 的 AgentRunner 循环、
OpenHarness 的 run_query() while 循环，

实现 LLM 调用 → tool_call 检测 → 工具执行 → 结果回传 → 循环 的核心模式。

关键设计：
- while 循环：LLM 返回 tool_call 时继续循环，纯文本回复时结束
- max_turns 限制：防止无限循环
- 工具并发执行：只读工具可并发（参考 Claude Code 分区执行）
- Auto-compact 检查：token 超限时自动压缩上下文
- 消息历史管理：维护完整的 tool_call/tool_result 配对

API:
- run_stream(): 推荐用法，async generator yield StreamEvent，可实时显示进度
- run(): 兼容接口，内部调用 run_stream，收集最终结果返回 AgentLoopResult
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
    """Agent Loop 执行结果"""

    content: str = ""
    tool_calls_made: int = 0
    total_tokens: int = 0
    turns: int = 0
    messages: List[Dict[str, Any]] = field(default_factory=list)


class AgentLoop:
    """工具调用循环

    实现 LLM 调用 → tool_call 检测 → 工具执行 → 结果回传 → 循环 的核心模式。

    使用方式：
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
            provider: LLM 提供商实例
            tool_registry: 工具注册表
            max_turns: 最大循环次数
            compact_callback: Auto-compact 回调函数，接收 messages 返回压缩后的 messages
            llm_retries: LLM 调用重试次数（针对超时等瞬时错误）
            llm_retry_delay: 重试间隔秒数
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
        """执行 Agent Loop（兼容接口，内部走 run_stream）

        Returns:
            AgentLoopResult 执行结果
        """
        result = AgentLoopResult()
        async for event in self.run_stream(
            messages=messages,
            tools=tools,
            max_turns=max_turns,
            system_prompt=system_prompt,
        ):
            # 从事件流提取最终状态
            if isinstance(event, StreamEnd):
                result.turns = event.total_turns
                result.tool_calls_made = event.total_tool_calls
                result.total_tokens = event.total_tokens
            elif isinstance(event, TextComplete) and event.is_final:
                result.content = event.text
        # messages 在 run_stream 内部维护，通过 self._last_messages 暴露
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
        """执行 Agent Loop（流式 API，yield StreamEvent）

        参考 OpenHarness、Claude Code 的 async generator 模式。
        每一步进展（LLM 调用、工具执行、turn 切换）都 yield 事件，
        Gateway/CLI 可实时渲染。

        Args:
            messages: 对话消息列表
            tools: function calling 格式工具 schema
            max_turns: 最大循环次数
            system_prompt: 系统提示
            session_id / runtime_id / user_query: 仅用于事件标注，可选

        Yields:
            StreamEvent 子类
        """
        max_turns = max_turns or self.max_turns
        max_tool_calls = max_turns * 3  # 硬上限：总工具调用次数不超过 max_turns * 3

        # 构建消息列表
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

            # TurnBudget 预警：达到阈值时插入 system 消息提示 LLM 收尾
            if not budget_warned and total_turns >= int(max_turns * self.budget_warn_ratio):
                remaining = max_turns - total_turns + 1
                warning_msg = {
                    "role": "system",
                    "content": (
                        f"⚠ 预算警告：你已用 {total_turns}/{max_turns} 轮，仅剩 {remaining} 轮。"
                        f"请立即收尾：1) 完成手上最关键的一步；"
                        f"2) 用 task_manage 标记剩余任务为 completed 或 deleted；"
                        f"3) 给出最终回复。不要开始新的调研或长链工具调用。"
                    ),
                }
                working_messages.append(warning_msg)
                logger.warning(f"[TurnBudget] {total_turns}/{max_turns} 轮，已插入收尾提示")
                budget_warned = True

            # Phase O: Abort 检查
            try:
                from arh.runtime.abort import get_current_scope
                scope = get_current_scope()
                if scope is not None and scope.is_aborted:
                    from arh.core.stream_events import AbortEvent
                    yield AbortEvent(reason=scope.reason or "已中止")
                    self._last_messages = working_messages
                    yield StreamEnd(
                        total_turns=total_turns, total_tool_calls=total_tool_calls,
                        total_tokens=total_tokens, success=False,
                    )
                    return
            except ImportError:
                pass

            # /steer 注入：用户在 turn 之间通过命令注入新指导
            if session_id:
                try:
                    from arh.runtime.interaction_buffer import consume_steer
                    steer_msgs = consume_steer(session_id)
                    for sm in steer_msgs:
                        working_messages.append({
                            "role": "system",
                            "content": f"[用户 /steer 注入]：{sm}",
                        })
                        logger.info(f"[Steer] 注入用户指令: {sm[:80]}")
                except Exception:
                    pass

            yield TurnStart(turn=total_turns)

            # Auto-compact 检查
            if self.compact_callback:
                try:
                    working_messages = await self.compact_callback(working_messages)
                except Exception as e:
                    logger.warning(f"compact_callback 失败: {e}")

            # 调用 LLM（带重试）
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
                    yield ErrorEvent(message=f"LLM 认证失败: {e}", stage="llm_call")
                    yield StreamEnd(
                        total_turns=total_turns, total_tool_calls=total_tool_calls,
                        total_tokens=total_tokens, success=False,
                    )
                    self._last_messages = working_messages
                    return
                except Exception as e:
                    # P1.2+P1.4: 用 classifier + 指数退避 + Retry-After
                    from arh.llm.error_classifier import (
                        classify_error, is_retryable, get_retry_delay,
                        extract_retry_after, ErrorKind,
                    )
                    kind = classify_error(e)
                    retryable = is_retryable(kind) and attempt <= self.llm_retries

                    if not retryable:
                        # 重试用光 —— 尝试 fallback model
                        if attempt > self.llm_retries:
                            switched = await self._try_fallback_provider(kind)
                            if switched:
                                # 切模型成功 → 重置 attempt 重试（最多 1 次）
                                logger.warning(
                                    f"[Fallback] 重试耗尽，已切换到 fallback model，立即重试"
                                )
                                try:
                                    llm_response = await self.provider.chat(
                                        messages=working_messages,
                                        tools=tool_schemas if tool_schemas else None,
                                    )
                                    break
                                except Exception as e2:
                                    logger.error(f"[Fallback] 切换后仍失败: {e2}")
                                    # 继续 fallthrough 到 ErrorEvent

                        logger.error(
                            f"Agent Loop LLM 调用失败 [{kind.value}]: {e}",
                            exc_info=True,
                        )
                        yield ErrorEvent(
                            message=f"LLM 调用失败 ({kind.value}): {e}",
                            stage="llm_call",
                        )
                        yield StreamEnd(
                            total_turns=total_turns, total_tool_calls=total_tool_calls,
                            total_tokens=total_tokens, success=False,
                        )
                        self._last_messages = working_messages
                        return

                    # 计算延迟：优先 Retry-After，否则指数退避 + jitter
                    retry_after = extract_retry_after(e)
                    delay = get_retry_delay(kind, attempt - 1, retry_after_seconds=retry_after)
                    logger.warning(
                        f"LLM 调用失败 [{kind.value}] attempt={attempt}/"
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

            # 构建助手消息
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

            # 无工具调用 → 循环结束
            if not llm_response.has_tool_calls:
                final_content = llm_response.content or ""
                yield TextComplete(text=final_content, is_final=True)
                yield TurnEnd(turn=total_turns, tool_calls_in_turn=0)
                logger.debug(f"Agent Loop 结束: {total_turns} 轮, {total_tool_calls} 次工具调用")
                self._last_messages = working_messages
                yield StreamEnd(
                    total_turns=total_turns,
                    total_tool_calls=total_tool_calls,
                    total_tokens=total_tokens,
                    success=True,
                )
                return

            # 有工具调用 → 执行工具（流式）
            tool_calls_in_turn = len(llm_response.tool_calls)
            total_tool_calls += tool_calls_in_turn

            # 硬上限：总工具调用次数
            if total_tool_calls > max_tool_calls:
                logger.warning(f"Agent Loop 达到最大工具调用次数 {max_tool_calls}，强制结束")
                # 把这次工具调用转为文本回复
                tool_names = [tc.name for tc in llm_response.tool_calls]
                final_content = (
                    f"已达到最大工具调用次数限制 ({max_tool_calls} 次)。"
                    f"本想调用的工具: {', '.join(tool_names)}"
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

            logger.info(f"LLM 请求调用 {tool_calls_in_turn} 个工具")

            tool_results: Dict[str, ToolResult] = {}
            async for ev_or_result in self._execute_tools_stream(llm_response.tool_calls):
                if isinstance(ev_or_result, StreamEvent):
                    yield ev_or_result
                else:
                    # 收尾时返回 (tc_id, result) 配对
                    tc_id, result = ev_or_result
                    tool_results[tc_id] = result

            # 把工具结果按原顺序追加到 messages
            for tc in llm_response.tool_calls:
                tr = tool_results.get(tc.id, ToolResult.internal_error("未执行"))
                max_chars = getattr(tr, '_max_chars_for_content', 8000)
                working_messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": tr.to_message_content(max_chars=max_chars),
                })

            yield TurnEnd(turn=total_turns, tool_calls_in_turn=tool_calls_in_turn)

        # 达到最大轮数
        final_content = (
            last_response.content if last_response and last_response.content
            else f"达到最大工具调用轮数限制 ({max_turns} 轮)"
        )
        yield TextComplete(text=final_content, is_final=True)
        logger.warning(f"Agent Loop 达到最大轮数 {max_turns}")
        self._last_messages = working_messages
        yield StreamEnd(
            total_turns=total_turns,
            total_tool_calls=total_tool_calls,
            total_tokens=total_tokens,
            success=False,
        )

    async def _execute_tools(self, tool_calls: List[ToolCall]) -> List[ToolResult]:
        """执行工具调用，支持并发（兼容接口，不流式）

        只读工具可并发执行，写入工具串行执行。
        """
        if not self.tool_registry:
            return [ToolResult(error="工具注册表未初始化", is_error=True)] * len(tool_calls)

        # 分类：只读 vs 写入
        read_only_calls = []
        write_calls = []

        for tc in tool_calls:
            tool = self.tool_registry.get_tool(tc.name)
            if tool and tool.is_read_only():
                read_only_calls.append(tc)
            else:
                write_calls.append(tc)

        results_map: Dict[str, ToolResult] = {}

        # 并发执行只读工具
        if read_only_calls:
            tasks = [self._execute_single(tc) for tc in read_only_calls]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for tc, r in zip(read_only_calls, results):
                if isinstance(r, Exception):
                    results_map[tc.id] = ToolResult(error=str(r), is_error=True)
                else:
                    results_map[tc.id] = r

        # 串行执行写入工具
        for tc in write_calls:
            results_map[tc.id] = await self._execute_single(tc)

        # 按原始顺序返回
        return [results_map.get(tc.id, ToolResult(error="未执行", is_error=True)) for tc in tool_calls]

    async def _execute_tools_stream(self, tool_calls: List[ToolCall]) -> AsyncIterator:
        """流式执行工具：先发 ToolCallStart，并行/串行执行，然后发 ToolCallComplete/Error，
        最后 yield (tc_id, ToolResult) tuple 让上层收集。

        策略（Phase N 三级并发）：
        - read_only + parallel_safe 一起并发
        - exclusive 串行
        """
        if not self.tool_registry:
            for tc in tool_calls:
                err = ToolResult.internal_error("工具注册表未初始化")
                yield ToolCallError(tool_call_id=tc.id, tool_name=tc.name, error="工具注册表未初始化")
                yield (tc.id, err)
            return

        # 先发所有 ToolCallStart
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

        # Phase N: 按 concurrency_class 分组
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

        # 并发执行（read_only + parallel_safe）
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

        # 串行执行 exclusive 工具
        for tc in exclusive_calls:
            t0 = time.time()
            results_map[tc.id] = await self._execute_single(tc)
            timing_map[tc.id] = time.time() - t0

        # 发完成事件 + 收尾返回 (id, result)
        for tc in tool_calls:
            r = results_map.get(tc.id, ToolResult.internal_error("未执行"))
            duration_ms = int(timing_map.get(tc.id, 0) * 1000)
            if r.is_error:
                yield ToolCallError(
                    tool_call_id=tc.id, tool_name=tc.name,
                    error=r.error or "", error_category=r.error_category,
                    duration_ms=duration_ms,
                )
            else:
                preview = (r.output or "")[:200].replace("\n", " ")
                yield ToolCallComplete(
                    tool_call_id=tc.id, tool_name=tc.name,
                    output_preview=preview, duration_ms=duration_ms,
                )
            yield (tc.id, r)

    async def _execute_single(self, tool_call: ToolCall) -> ToolResult:
        """执行单个工具调用

        支持：
        - PermissionMode 检查（plan 模式下 write 工具被拦截；accept_edits/yolo 免询问）
        - 审批提前：审批等待不计入 tool.get_timeout()（修复 600s 超时 bug）
        - ToolInputError 捕获 → 转为 input_error 结果
        - 工具超时 → asyncio.wait_for
        - 结果大小截断 → get_max_result_chars
        - 实时事件：通过 event_bus 发布 agent.tool_call.start / agent.tool_call.end
        """
        if not self.tool_registry:
            return ToolResult.internal_error("工具注册表未初始化")

        tool = self.tool_registry.get_tool(tool_call.name)
        if not tool:
            return ToolResult.not_found_error(f"工具 '{tool_call.name}' 未注册")

        # 1) PermissionMode 检查（新）：plan 模式下 write 工具被拦截
        session_id = ""
        try:
            from arh.runtime.permission_mode import (
                get_current_state, PermissionMode,
            )
            pstate = get_current_state()
            if pstate is not None and tool.requires_plan() and not pstate.can_call_write_tool():
                logger.warning(
                    f"[PermissionMode=plan] 工具 {tool_call.name} 在 plan 模式下被拦截"
                )
                return ToolResult.auth_error(
                    f"工具 '{tool_call.name}' 是写入性工具，当前处于 Plan 模式。"
                    f"请先：1) 用 task_manage(create) 分解步骤；2) 调 exit_plan_mode(summary=...) "
                    f"提交完整计划请求批准。只读工具（read_file / grep / glob / search_paper / web_search）在 Plan 模式下可直接使用。"
                )
        except ImportError:
            pass

        # 2) 旧 PlanModeGate 兼容（保留但弱化——新 PermissionMode 已覆盖）
        try:
            from arh.runtime.plan_mode import get_current_plan_gate
            gate = get_current_plan_gate()
            if gate is not None and tool.requires_plan() and not gate.can_call_tool(True):
                logger.warning(
                    f"[PlanGate-legacy] 工具 {tool_call.name} 在 plan 模式下被拦截"
                )
                return ToolResult.auth_error(
                    f"工具 '{tool_call.name}' 是写入性工具，需先调用 exit_plan_mode 提交计划并通过用户审批后才能使用。"
                    f"请先：1) 用 task_manage(create) 列出执行步骤；2) 调 exit_plan_mode(summary=...) 申请执行。"
                )
        except ImportError:
            pass

        args = tool_call.parse_arguments()
        logger.info(f"执行工具: {tool_call.name}, 参数: {json.dumps(args, ensure_ascii=False)[:200]}")

        # 3) 审批提前（在 wait_for 外）—— 修复 "审批等待被 600s 超时掐掉" bug
        # 目前针对 exec 工具做审批；其他写入工具由 PermissionMode 控制
        if tool_call.name == "exec":
            try:
                # 取当前 session_id 供规则匹配 & YOLO 判断
                try:
                    from arh.runtime.current import get_current_session
                    cur_sess = get_current_session()
                    session_id = getattr(cur_sess, "session_id", "") or ""
                except Exception:
                    session_id = ""

                command = args.get("command", "")
                workdir = args.get("workdir", "") or ""
                if not workdir:
                    # 兜底：用当前进程 cwd，让审批面板能显示出实际工作目录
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
                        logger.warning(f"[exec] 拒绝执行: {command[:80]} ({reason})")
                        return ToolResult.auth_error(reason)
            except Exception as e:
                logger.error(f"[approval] 审批阶段异常: {e}", exc_info=True)
                return ToolResult.auth_error(f"审批阶段异常: {e}")

        # 发布工具调用开始事件（让 UI/CLI 实时显示）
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
            logger.warning(f"工具 {tool_call.name} 执行超时 ({timeout}s)")
            result = ToolResult.network_error(
                f"工具 {tool_call.name} 执行超时 ({timeout}s)。"
                f"如果是长耗时命令请改用 background=true（对于 exec 工具）或将任务拆分。"
            )
        except ToolInputError as e:
            logger.warning(f"工具 {tool_call.name} 参数错误: {e}")
            result = ToolResult.input_error(str(e), param=e.param)
        except Exception as e:
            logger.error(f"工具 {tool_call.name} 执行失败: {e}", exc_info=True)
            result = ToolResult.internal_error(str(e))

        # 发布工具调用结束事件
        try:
            await event_bus.publish("agent.tool_call.end", {
                "name": tool_call.name,
                "is_error": result.is_error,
                "error_category": result.error_category,
                "output_preview": (result.output or result.error or "")[:200],
            })
        except Exception:
            pass

        # 结果大小截断
        max_chars = tool.get_max_result_chars()
        result._max_chars_for_content = max_chars
        return result

    async def _try_fallback_provider(self, error_kind) -> bool:
        """尝试切到 fallback provider/model（参考 hermes 的 /model switch）

        当 error_kind 是 rate_limit / overloaded / server_error 时：
        从 config.llm.fallback.fallback_models 列表里找下一个候选，替换 self.provider

        Returns:
            True: 成功切换；False: 无 fallback 或切换失败
        """
        try:
            from arh.core.config import get_config
            from arh.llm.registry import llm_registry
            from arh.llm.error_classifier import ErrorKind
        except ImportError:
            return False

        # 只对这几类错误尝试切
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

        # 构造新 provider
        cur_model = getattr(self.provider, "model", "")
        # 跳过当前正在用的那个
        for cand in fallback_models:
            if cand == cur_model:
                continue
            # 格式 "provider/model" 或纯 model 名（默认同 provider）
            if "/" in cand:
                # 例：openai/gpt-4 / qwen/qwen-plus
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
                    f"[Fallback] 切换模型：{old_model} → {model_name} "
                    f"(provider={prov_name}) 因 {error_kind.value}"
                )
                return True
            except Exception as e:
                logger.debug(f"[Fallback] 候选 {cand} 构造失败: {e}")
                continue
        return False

    @staticmethod
    def _is_retryable_error(error: Exception) -> bool:
        """判断 LLM 错误是否可重试

        可重试：超时、连接错误、429 限流、503 过载、500/502 服务器错误、
                  上游代理返回不完整响应（choices 缺失 / NoneType）
        不可重试：401 认证、400 参数错误、404 模型不存在
        """
        error_str = str(error).lower()
        error_type = type(error).__name__

        # 超时和连接错误
        if any(kw in error_str for kw in ("timeout", "timed out", "connection", "connecttimeout")):
            return True
        if "timeout" in error_type.lower() or "connect" in error_type.lower():
            return True

        # HTTP 状态码
        if "429" in error_str:  # 限流
            return True
        if "503" in error_str or "overloaded" in error_str:  # 过载
            return True
        if "500" in error_str or "502" in error_str:  # 服务器错误
            return True

        # 上游代理返回不完整响应（P0 紧急修复补充）
        if any(kw in error_str for kw in (
            "nonetype", "subscriptable",
            "choices 为空", "choices 缺失",
            "无效响应", "invalid response",
            "返回 none", "model_dump",
        )):
            return True

        return False
