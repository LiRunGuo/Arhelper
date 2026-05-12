"""
AgentRuntime — Agent 运行时

参考 OpenClaw 的 Agent Runtime 分层设计，封装一个 Agent 的完整执行环境：
- AgentLoop（LLM 工具调用循环）
- ToolRegistry（工具注册表）
- Memory / Persona / Conversation（上下文与记忆）
- PreDispatchHook（LLM 调用前的短路链：插件 / NLU 意图）

API:
- dispatch(request) → str：兼容接口，跑完整流程后返回 reply 文本
- dispatch_stream(request) → AsyncIterator[StreamEvent]：流式主入口，所有功能在此实现
- execute(request) → AgentResponse：等同 dispatch_stream + 聚合结果

历史变迁：
- v0：单文件 main loop
- v1：引入 Pipeline 8 阶段（NLU/Plugin/Intent/Memory/LLMChat/.../Respond）
- v2 (本版本)：Pipeline 已废弃，dispatch_stream 是唯一引擎；
  原 Pipeline 的 Plugin / NLU / Intent 短路逻辑迁移为 PreDispatchHook
"""

import asyncio
import time
import uuid
from typing import Any, AsyncIterator, Callable, Dict, List, Optional

from arh.core.logger import get_logger
from arh.core.stream_events import (
    StreamEvent, StreamStart, StreamEnd, TextComplete, ErrorEvent,
)
from arh.gateway.base import UnifiedMessage
from arh.gateway.session_store import SessionInfo
from arh.runtime.context import RuntimeContext
from arh.runtime.request import AgentRequest, AgentResponse

logger = get_logger(__name__)


class AgentRuntime:
    """Agent 运行时

    dispatch_stream 是唯一引擎；所有路径（流式 / 非流式 / SubAgent）共用之。

    用法：
        runtime = AgentRuntime(runtime_id="default", max_turns=30)
        async for ev in runtime.dispatch_stream(request):
            ...
        # 或非流式：
        response = await runtime.execute(request)
    """

    def __init__(
        self,
        runtime_id: str = "default",
        max_turns: int = 10,
        tool_allow: Optional[List[str]] = None,
        tool_deny: Optional[List[str]] = None,
        parent_runtime: Optional["AgentRuntime"] = None,
        memory_scope: str = "shared",
        predispatch_hooks: Optional[List[Callable]] = None,
    ):
        """
        Args:
            runtime_id: Runtime 实例标识
            max_turns: 最大工具调用轮数
            tool_allow: 工具白名单（None=不限制）
            tool_deny: 工具黑名单
            parent_runtime: 父 Runtime（SubAgent 场景）
            memory_scope: "shared"（共享父 memory）| "isolated"（独立 memory）
            predispatch_hooks: LLM 调用前的短路 hook 链（None=用默认链）
        """
        self.runtime_id = runtime_id
        self._default_max_turns = max_turns
        self._default_tool_allow = tool_allow
        self._default_tool_deny = tool_deny
        self._parent = parent_runtime
        self._memory_scope = memory_scope
        self._current_abort_scope = None  # Phase O: 暴露给外部 CLI 中断
        # Skill 审批回调：async fn(ExtractedSkill) -> bool
        # 由外部（如 CLI adapter）通过 set_skill_approval_callback 设置
        self._skill_approval_callback = None
        # 当前活跃的 provider 实例 + 元信息（由 switch_model 更新）
        self._active_provider = None       # BaseLLMProvider 实例
        self._active_provider_id = ""      # provider id（如 "anthropic"）
        self._active_model_id = ""         # model id（如 "claude-sonnet-4-20250514"）
        # PreDispatchHook 链（LLM 调用前的短路逻辑：插件分发 / NLU 意图）
        if predispatch_hooks is None:
            from arh.runtime.predispatch import get_default_hooks
            self._predispatch_hooks = list(get_default_hooks())
        else:
            self._predispatch_hooks = list(predispatch_hooks)

    def swap_provider(
        self,
        new_provider: Any,
        provider_id: str = "",
        model_id: str = "",
    ) -> None:
        """替换当前活跃的 provider 实例（模型切换后调用）

        让下一次 dispatch/dispatch_stream 使用新的 provider，
        而不需要重启 AgentRuntime。

        Args:
            new_provider: BaseLLMProvider 子类实例
            provider_id: provider id（如 "anthropic"）
            model_id: model id（如 "claude-sonnet-4-20250514"）
        """
        self._active_provider = new_provider
        if provider_id:
            self._active_provider_id = provider_id
        if model_id:
            self._active_model_id = model_id
        logger.info(
            f"[Runtime {self.runtime_id}] swap_provider: "
            f"{provider_id}/{model_id}"
        )

    @property
    def active_provider(self) -> Any:
        """当前活跃的 provider 实例"""
        return self._active_provider

    @property
    def active_provider_id(self) -> str:
        """当前活跃的 provider id"""
        return self._active_provider_id

    @property
    def active_model_id(self) -> str:
        """当前活跃的 model id"""
        return self._active_model_id

    def set_skill_approval_callback(self, callback) -> None:
        """设置 Skill 提取的审批回调

        Args:
            callback: async fn(ExtractedSkill) -> bool
                      True=用户确认保存，False=拒绝
        """
        self._skill_approval_callback = callback

    def add_predispatch_hook(self, hook: Callable) -> None:
        """追加一个 PreDispatchHook 到链尾

        hook 签名：`async (message, session) -> Optional[str]`
        返回 str 即短路（dispatch_stream 直接 yield 该 reply 并结束）。
        """
        self._predispatch_hooks.append(hook)

    @property
    def depth(self) -> int:
        """当前 Runtime 在 SubAgent 树中的深度"""
        if self._parent is None:
            return 0
        return self._parent.depth + 1

    # ---- 对外主入口 ----

    async def dispatch(self, request: Any) -> str:
        """处理一次请求

        兼容两种调用方式：
        1. Gateway 风格：request 是 dict {"message": UnifiedMessage, "session": SessionInfo}
        2. Runtime 风格：request 是 AgentRequest 实例

        返回纯文本 reply（Gateway 需要 str），AgentResponse 详情通过日志记录。
        """
        # 归一化到 AgentRequest
        if isinstance(request, AgentRequest):
            agent_request = request
        elif isinstance(request, dict):
            message = request.get("message")
            session = request.get("session")
            if message is None or session is None:
                logger.error(f"[Runtime {self.runtime_id}] 无效 request: {request}")
                return "无效请求"
            agent_request = AgentRequest(message=message, session=session)
        else:
            logger.error(f"[Runtime {self.runtime_id}] 不支持的 request 类型: {type(request)}")
            return "不支持的请求类型"

        response = await self.execute(agent_request)
        return response.reply

    async def execute(self, request: AgentRequest) -> AgentResponse:
        """执行一次 AgentRequest，返回 AgentResponse

        实现：跑 dispatch_stream 并聚合事件，避免与流式路径出现行为分歧。
        历史上这里走的是独立的 Pipeline → LLMChatStage → AgentLoop 路径，
        但 dispatch_stream 已经实现了所有功能（MemoryInject / ContextEngine /
        Active task / SessionReflector / SkillExtractor / Hallucination check / ...），
        独立 Pipeline 不仅是死代码，而且 fallback / 自动 provider 切换 / artifact tracker
        等关键能力 Pipeline 路径完全没有。统一到 dispatch_stream 后两条路径行为一致。
        """
        from arh.core.stream_events import (
            StreamEnd, TextComplete, ErrorEvent,
        )

        logger.info(
            f"[Runtime {self.runtime_id}] execute request "
            f"session={request.session.session_id} (via dispatch_stream)"
        )

        final_text = ""
        last_stream_end: Optional[StreamEnd] = None
        last_error: Optional[str] = None
        artifact_amendments: list = []
        metadata: Dict[str, Any] = {}

        async for ev in self.dispatch_stream(request):
            if isinstance(ev, ErrorEvent):
                last_error = ev.message
            elif isinstance(ev, StreamEnd):
                last_stream_end = ev
            elif isinstance(ev, TextComplete):
                if ev.is_final:
                    final_text = ev.text
                elif getattr(ev, "is_amendment", False) and ev.text:
                    # artifact 摘要 / 幻觉警告 / queue 提示 等附加片段
                    artifact_amendments.append(ev.text)

        if last_error and not final_text:
            return AgentResponse.from_error(last_error)

        # 把 amendments 拼回 reply（dispatch_stream 内部已经拼到 final_text，
        # 这里拼接是为了兼容历史调用方期望"reply 包含全部输出"的语义）
        reply = final_text
        for amendment in artifact_amendments:
            if amendment not in reply:
                reply = reply + "\n\n" + amendment

        return AgentResponse(
            reply=reply,
            is_error=last_error is not None and not final_text,
            error_message=last_error if not final_text else None,
            tool_calls_made=last_stream_end.total_tool_calls if last_stream_end else 0,
            turns=last_stream_end.total_turns if last_stream_end else 0,
            metadata={
                "stream_end_success": (
                    last_stream_end.success if last_stream_end else False
                ),
                "total_tokens": (
                    last_stream_end.total_tokens if last_stream_end else 0
                ),
            },
        )

    # ---- 内部 ----

    def _build_context(self, request: AgentRequest) -> RuntimeContext:
        """根据 request + Runtime 默认值构建 RuntimeContext"""
        # tool 策略：request 优先，未提供则用 Runtime 默认
        tool_allow = request.tool_allow if request.tool_allow is not None else self._default_tool_allow
        tool_deny = self._default_tool_deny

        max_turns = request.max_turns if request.max_turns else self._default_max_turns
        persona_id = request.persona_id  # 未指定则由下游默认

        return RuntimeContext(
            session=request.session,
            tool_allow=tool_allow,
            tool_deny=tool_deny,
            max_turns=max_turns,
            persona_id=persona_id,
            depth=self.depth,
            parent_runtime_id=self._parent.runtime_id if self._parent else None,
            memory_scope=self._memory_scope,
        )

    # ---- 流式接口 ----

    async def dispatch_stream(self, request: Any) -> AsyncIterator[StreamEvent]:
        """流式版 dispatch — yield StreamEvent

        当前实现：直接走 AgentLoop.run_stream，跳过 Pipeline 的 NLU/Plugin/IntentHandle。
        优势：低延迟、事件颗粒度高
        劣势：跳过插件/意图分发（适用于以工具为主的对话）

        若需要走完整 Pipeline，请用 dispatch()。
        """
        # 归一化
        if isinstance(request, AgentRequest):
            agent_request = request
        elif isinstance(request, dict):
            message = request.get("message")
            session = request.get("session")
            if message is None or session is None:
                yield ErrorEvent(message="无效请求", stage="dispatch_stream")
                return
            agent_request = AgentRequest(message=message, session=session)
        else:
            yield ErrorEvent(message=f"不支持的 request 类型: {type(request)}", stage="dispatch_stream")
            return

        ctx = self._build_context(agent_request)

        # 注入 contextvars
        from arh.runtime.current import (
            set_current_runtime, reset_current_runtime,
            set_current_session, reset_current_session,
            init_file_ops, reset_file_ops,
        )
        from arh.runtime.permission_mode import (
            init_for_dispatch as init_perm_mode,
            reset_state as reset_perm_mode,
            get_state as get_perm_state,
            PermissionMode,
        )
        from arh.runtime.artifact_tracker import (
            init_artifact_tracker, reset_artifact_tracker, get_current_tracker,
        )
        from arh.runtime.abort import AbortScope, set_current_scope, reset_current_scope
        from arh.core.stream_events import PlanModeEnter, PlanModeExit

        rt_token = set_current_runtime(self)
        sess_token = set_current_session(agent_request.session)
        fops_token = init_file_ops()
        # PermissionMode：从 session 持久化状态初始化（旧 PlanModeGate 双轨已废弃，统一到此）
        perm_state, perm_token = init_perm_mode(session_id=ctx.session.session_id)
        tracker, tracker_token = init_artifact_tracker()
        abort_scope = AbortScope(name=f"dispatch-{ctx.session.session_id}")
        scope_token = set_current_scope(abort_scope)
        self._current_abort_scope = abort_scope  # 暴露给外部（CLI Ctrl+C 可调）

        # 设置 session context，让本次 dispatch 期间的所有日志都带 [session_id] 标签
        from arh.core.logger import set_session_context, clear_session_context
        set_session_context(ctx.session.session_id)

        # 默认不进 plan（对齐 Claude Code）：LLM 自行判断复杂度决定是否 enter_plan_mode
        # 仅当用户之前显式 /mode plan 切换到 plan 后保持
        if perm_state.mode == PermissionMode.PLAN:
            yield PlanModeEnter(
                reason=f"当前处于 Plan 模式（{perm_state.plan_reason or '用户切换'}），"
                       f"写入工具会被拦截。LLM 需调 exit_plan_mode 申请批准。"
            )

        # ---- PreDispatchHook 短路：插件 + NLU 意图，命中则跳过 LLM ----
        # 仅在主 Agent (depth=0) 跑 hook；SubAgent / 系统级请求绕开
        if self.depth == 0 and not getattr(agent_request, "system_prompt_override", None):
            try:
                from arh.runtime.predispatch import run_hooks
                short_circuit_reply = await run_hooks(
                    self._predispatch_hooks,
                    agent_request.message,
                    agent_request.session,
                )
            except Exception as e:
                logger.debug(f"PreDispatchHook 整体异常（已吞）: {e}")
                short_circuit_reply = None

            if short_circuit_reply is not None:
                # 命中短路：发最小事件流，结束 dispatch
                from arh.core.stream_events import StreamStart, StreamEnd
                yield StreamStart(
                    session_id=ctx.session.session_id,
                    runtime_id=self.runtime_id,
                    user_query=agent_request.message.content[:200],
                )
                yield TextComplete(
                    text=short_circuit_reply, is_final=True, format="markdown",
                )
                yield StreamEnd(
                    total_turns=0, total_tool_calls=0, total_tokens=0, success=True,
                )
                # 保存对话历史
                if ctx.session.conversation_id:
                    try:
                        from arh.data.conversation import conversation_manager
                        conversation_manager.add_message(
                            ctx.session.conversation_id, "user",
                            agent_request.message.content,
                        )
                        conversation_manager.add_message(
                            ctx.session.conversation_id, "assistant",
                            short_circuit_reply,
                        )
                    except Exception as e:
                        logger.debug(f"短路 reply 历史保存失败: {e}")
                # 走 finally 清理 contextvars
                reset_artifact_tracker(tracker_token)
                reset_perm_mode(perm_token)
                reset_file_ops(fops_token)
                reset_current_runtime(rt_token)
                reset_current_session(sess_token)
                reset_current_scope(scope_token)
                clear_session_context()
                self._current_abort_scope = None
                return

        # L2 反思：标记会话开始
        try:
            from arh.runtime.session_reflector import get_reflector
            get_reflector().on_session_start(ctx.session.session_id)
        except Exception as e:
            logger.debug(f"session_reflector on_session_start 失败: {e}")

        try:
            # 准备 system_prompt + messages
            from arh.llm.prompt import ContextBuilder
            from arh.llm.registry import llm_registry
            from arh.tools.registry import tool_registry
            from arh.core.config import (
                get_config, get_effective_llm_config, get_effective_provider_name,
            )
            from arh.core.agent_loop import AgentLoop

            config = get_config()
            # 关键：应用 RuntimeOverride，让 /llm set model=xxx 立刻生效
            # （不能直接 config.llm.model_dump()，那是基础配置不含 override）
            effective_llm = get_effective_llm_config()
            effective_provider_name = get_effective_provider_name()

            # 优先使用 swap_provider() 注入的 provider（模型切换后生效）
            if self._active_provider is not None:
                provider = self._active_provider
                active_provider_name = self._active_provider_id or config.llm.provider
            else:
                provider_cls = llm_registry.get(effective_provider_name)
                if provider_cls is None:
                    yield ErrorEvent(message=f"LLM provider {effective_provider_name} 未注册", stage="dispatch_stream")
                    return

                # P1.5: 智能 Provider 选择
                # - 主 provider 明确 auth_failed → 降级（key 错了不重试）
                # - unreachable 可能是瞬时网络故障，让 LLM 调用自己去尝试 + 重试
                # - 无健康替代时不盲目降级（避免切到没装模型的 ollama）
                # 同时：相同配置下复用 ProviderCache 缓存的实例（消除每轮重建 httpx Client）
                from arh.llm.provider_cache import get_or_build as cached_provider
                active_provider_name = effective_provider_name
                try:
                    from arh.llm.provider_registry import provider_registry
                    primary_info = provider_registry.get(effective_provider_name)
                    should_downgrade = (
                        primary_info is not None
                        and primary_info.health_status == "auth_failed"
                    )
                    if should_downgrade:
                        healthy = provider_registry.list_healthy()
                        if healthy:
                            alt = healthy[0]
                            alt_cls = llm_registry.get(alt.name)
                            if alt_cls is not None:
                                logger.warning(
                                    f"[Provider] 主 provider {effective_provider_name} "
                                    f"状态为 {primary_info.health_status}，自动切换到 {alt.name}"
                                )
                                active_provider_name = alt.name
                                # 用替代 provider 的配置
                                alt_cfg = dict(effective_llm)
                                alt_cfg["provider"] = alt.name
                                if alt.default_base_url:
                                    alt_cfg["base_url"] = alt.default_base_url
                                if alt.default_model:
                                    alt_cfg["model"] = alt.default_model
                                import os
                                if alt.env_key:
                                    alt_cfg["api_key"] = os.environ.get(alt.env_key, "") or "any"
                                provider = cached_provider(alt.name, alt_cfg, alt_cls)
                            else:
                                provider = cached_provider(
                                    effective_provider_name, effective_llm, provider_cls,
                                )
                        else:
                            logger.warning(
                                f"[Provider] 主 provider 认证失败但无健康替代，"
                                f"仍用 {effective_provider_name}（会报 auth 错）"
                            )
                            provider = cached_provider(
                                effective_provider_name, effective_llm, provider_cls,
                            )
                    else:
                        # 不降级（healthy/unknown/unreachable 都直接用主 provider）
                        if primary_info and primary_info.health_status == "unreachable":
                            logger.info(
                                f"[Provider] 主 provider {effective_provider_name} 探测为 unreachable，"
                                f"但仍尝试调用（可能是探测瞬时故障或探测端点差异）"
                            )
                        provider = cached_provider(
                            effective_provider_name, effective_llm, provider_cls,
                        )
                except Exception as e:
                    logger.debug(f"Provider 健康检查失败（忽略）: {e}")
                    provider = cached_provider(
                        effective_provider_name, effective_llm, provider_cls,
                    )

            # 工具
            if not tool_registry.list_tools():
                tool_registry.auto_discover()
            tools = tool_registry.to_api_schemas()

            # system prompt
            # 如果 AgentRequest 指定了 system_prompt_override（如 SubAgent），直接用
            override = getattr(agent_request, "system_prompt_override", None)
            if override:
                base_system_prompt = override
                logger.info("[SystemPrompt] 使用 system_prompt_override（SubAgent 场景）")
            else:
                # 解析 persona（按 conversation.persona_id；没有则默认）
                persona_prompt_text = ""
                try:
                    from arh.interaction.persona import persona_manager
                    p = persona_manager.resolve_for_conversation(
                        conv_id=ctx.session.conversation_id,
                        persona_id=getattr(agent_request, "persona_id", None),
                    )
                    if p and getattr(p, "system_prompt", ""):
                        persona_prompt_text = p.system_prompt
                except Exception as e:
                    logger.debug(f"persona 解析失败: {e}")

                cb = ContextBuilder()
                base_system_prompt = cb.build(
                    tools=tools,
                    persona_prompt=persona_prompt_text,
                    channel=agent_request.message.channel,
                )

            # Phase L: 动态记忆召回
            try:
                from arh.interaction.memory_recall import recall_relevant
                from arh.core.stream_events import MemoryRecall as MRevt
                recalled = recall_relevant(agent_request.message.content, top_k=3)
                if recalled:
                    yield MRevt(
                        query=agent_request.message.content[:100],
                        recalled_memories=[
                            {"name": r.name, "score": round(r.score, 2), "age_days": int(r.age_days)}
                            for r in recalled
                        ],
                    )
                    memory_section = "\n\n## 相关历史记忆（已自动召回）\n\n" + "\n\n".join(
                        r.to_prompt_section() for r in recalled
                    )
                    system_prompt = base_system_prompt + memory_section
                else:
                    system_prompt = base_system_prompt
            except Exception as e:
                logger.debug(f"记忆召回失败: {e}")
                system_prompt = base_system_prompt

            # 修正 2: 注入当前 session 未完成任务（跨轮/跨会话）
            # 注意：严格按 session_id 过滤；同时限制"最近 24 小时内"以避免
            # 历史 session 残留任务永久污染（防御性，session_id 已修复后还要的兜底）
            try:
                from arh.runtime.task_store import task_store
                import time as _time
                _ttl_seconds = 24 * 3600   # 一天前的 task 不再注入
                _cutoff = _time.time() - _ttl_seconds

                pending_tasks = task_store.list(
                    session_id=ctx.session.session_id,
                    status="pending",
                    limit=10,
                )
                in_progress_tasks = task_store.list(
                    session_id=ctx.session.session_id,
                    status="in_progress",
                    limit=10,
                )
                # 过滤：只保留 created_at 较新的 task
                def _fresh(t):
                    ts = getattr(t, "created_at", 0) or 0
                    return ts >= _cutoff

                active_tasks = [t for t in (in_progress_tasks + pending_tasks) if _fresh(t)]
                stale_count = (
                    len(in_progress_tasks) + len(pending_tasks) - len(active_tasks)
                )
                if stale_count > 0:
                    logger.info(
                        f"[ActiveTasks] 过滤掉 {stale_count} 条 >24h 的过期任务"
                    )

                if active_tasks:
                    lines = ["\n\n## 📋 会话未完成任务（上次遗留，请先决定是否继续）\n"]
                    for t in active_tasks:
                        emoji = "🔄" if t.status == "in_progress" else "⏳"
                        lines.append(f"- {emoji} **#{t.id}** [{t.status}] {t.subject}")
                        if t.description:
                            lines.append(f"  _{t.description[:120]}_")
                    lines.append("")
                    lines.append(
                        "**用户新发消息后，请判断**：\n"
                        "1) 如果用户显式要求继续这些任务，用 `task_manage(update, status=in_progress)` 接着干\n"
                        "2) 如果是全新话题，用 `task_manage(update, status=deleted)` 清理过期 task\n"
                        "3) 不要假装这些 task 已完成"
                    )
                    system_prompt = system_prompt + "\n".join(lines)
                    logger.info(f"[ActiveTasks] 注入 {len(active_tasks)} 个未完成任务到 prompt")
            except Exception as e:
                logger.debug(f"注入未完成任务失败: {e}")

            # L2 反思：注入上次 session 的未完成摘要（若有）
            # 仅在主 Agent（depth=0）且不是 override prompt（子 Agent）场景触发
            try:
                if self.depth == 0 and not override:
                    from arh.runtime.session_reflector import (
                        get_reflector, SESSION_HANDOFF_PREFIX,
                    )
                    user_id = getattr(ctx.session, "user_id", "") or "_default"
                    channel = getattr(ctx.session, "channel", "")
                    # 只找"不同于当前 session"的最近总结
                    latest = get_reflector().find_latest_for_user(
                        user_id=user_id, channel=channel,
                    )
                    if latest and ctx.session.session_id not in latest:
                        handoff = (
                            f"\n\n{SESSION_HANDOFF_PREFIX}\n"
                            f"```markdown\n{latest}\n```\n"
                        )
                        system_prompt = system_prompt + handoff
                        logger.info(f"[SessionHandoff] 注入上次 session 摘要 ({len(latest)} 字)")
            except Exception as e:
                logger.debug(f"session handoff 注入失败: {e}")

            # 注入环境信息（python 解释器、可用包、workspace）
            # 解决"LLM 反复试 python/python3/.venv/python 才找对解释器"问题
            try:
                if self.depth == 0 and not override:
                    from arh.runtime.env_snapshot import get_snapshot
                    snap = get_snapshot()
                    if snap is not None:
                        system_prompt = system_prompt + "\n\n" + snap.to_prompt_block()
            except Exception as e:
                logger.debug(f"env_snapshot 注入失败: {e}")

            # 历史
            history = []
            if ctx.session.conversation_id:
                from arh.data.conversation import conversation_manager
                history = conversation_manager.get_history(ctx.session.conversation_id, max_turns=5)

            messages = list(history)
            messages.append({"role": "user", "content": agent_request.message.content})

            # Phase L: ContextEngine（替代旧 AutoCompactor）
            from arh.core.context_engine import ContextEngine
            from arh.core.stream_events import Compaction as CompactEvt

            # 读 provider 的 model_context_window（若已知），让压缩按比例触发
            # 参考 hermes-agent compression.threshold=0.5
            model_window = getattr(provider, "context_window", 0) or 0
            if not model_window:
                # 尝试从 ProviderDef / models.dev catalog 获取
                try:
                    from arh.llm.providers_def import resolve_provider_full
                    pdef = resolve_provider_full(config.llm.provider)
                    if pdef is not None:
                        model_name = config.llm.model
                        # 先从 models.dev 查找
                        from arh.llm.models_catalog import get_model_info, find_model
                        info = get_model_info(pdef.id, model_name)
                        if info is None:
                            info = find_model(model_name)
                        if info is not None:
                            model_window = info.context_length or 0
                    # 兜底：从 config 读
                    if not model_window:
                        model_window = getattr(config.llm.security, "max_context_tokens", 0) or 0
                except Exception:
                    model_window = getattr(config.llm.security, "max_context_tokens", 0) or 0

            context_engine = ContextEngine(
                provider=provider,
                max_tokens=getattr(config.llm.security, "auto_compact_threshold", 100_000),
                threshold_ratio=getattr(config.llm.security, "compress_threshold_ratio", 0.5),
                model_context_window=model_window,
                keep_recent_turns=4,
                protect_last_n=getattr(config.llm.security, "protect_last_n", 20),
            )

            # 把 context_engine 的 compact 函数包装成 AgentLoop 的 compact_callback
            compact_event_holder = []

            async def emit_compact_event(tokens_before, tokens_after, kept):
                compact_event_holder.append(CompactEvt(
                    tokens_before=tokens_before, tokens_after=tokens_after, messages_kept=kept,
                ))

            async def compact_cb(msgs):
                return await context_engine.compact(msgs, on_compact_event=emit_compact_event)

            loop = AgentLoop(
                provider=provider,
                tool_registry=tool_registry,
                max_turns=ctx.max_turns,
                compact_callback=compact_cb,
            )

            final_text = ""
            last_stream_end = None  # 记下本次 dispatch 的 StreamEnd 以便 reflector 统计
            tool_call_summary: List[Dict[str, Any]] = []  # 供 L3 skill_extractor 使用
            async for ev in loop.run_stream(
                messages=messages,
                tools=tools,
                max_turns=ctx.max_turns,
                system_prompt=system_prompt,
                session_id=ctx.session.session_id,
                runtime_id=self.runtime_id,
                user_query=agent_request.message.content,
            ):
                # 转发暂存的 Compaction 事件
                while compact_event_holder:
                    yield compact_event_holder.pop(0)

                # 监听到 exit_plan_mode 工具完成 → 发 PlanModeExit 事件
                # 通过比较工具完成前后的 PermissionMode 状态：
                #   完成前 PLAN，完成后非 PLAN  → 用户批准了，发 PlanModeExit
                from arh.core.stream_events import (
                    ToolCallComplete, ToolCallError, ToolCallStart, StreamEnd,
                )
                if (isinstance(ev, ToolCallComplete)
                        and ev.tool_name == "exit_plan_mode"):
                    # exit_plan_mode 工具内部已切换 PermissionMode；
                    # 这里读最新状态判断是否真的从 PLAN 切出
                    cur_state = get_perm_state(ctx.session.session_id)
                    if cur_state.mode != PermissionMode.PLAN:
                        yield PlanModeExit(
                            plan_summary=cur_state.approved_plan_summary or ""
                        )
                if isinstance(ev, StreamEnd):
                    last_stream_end = ev
                # 收集工具调用摘要供 L3 使用
                if isinstance(ev, ToolCallStart):
                    args_preview = ""
                    if ev.args:
                        for k in ("query", "command", "path", "url", "pattern", "action"):
                            if k in ev.args and ev.args[k]:
                                args_preview = f"{k}={str(ev.args[k])[:50]}"
                                break
                    tool_call_summary.append({
                        "name": ev.tool_name,
                        "args_preview": args_preview,
                        "success": True,
                    })
                elif isinstance(ev, ToolCallError):
                    # 找到对应调用，标记失败
                    for t in reversed(tool_call_summary):
                        if t["name"] == ev.tool_name and t.get("success"):
                            t["success"] = False
                            break
                yield ev
                if isinstance(ev, TextComplete) and ev.is_final:
                    final_text = ev.text

            # L2 反思：累加本次 dispatch 的统计到 session 级
            if last_stream_end is not None and self.depth == 0:
                try:
                    from arh.runtime.session_reflector import get_reflector
                    get_reflector().on_dispatch_end(
                        session_id=ctx.session.session_id,
                        turns=last_stream_end.total_turns,
                        tool_calls=last_stream_end.total_tool_calls,
                        tokens=last_stream_end.total_tokens,
                    )
                except Exception as e:
                    logger.debug(f"session_reflector on_dispatch_end 失败: {e}")

            # /queue 消费：本 dispatch 结束后看队列是否有 prompt，有就放到 user message 提示 LLM
            # 注意：真正"自动发起新 dispatch"的逻辑在 CLI 层（gateway 通知 adapter）
            try:
                if self.depth == 0:
                    from arh.runtime.interaction_buffer import peek_queued
                    queued = peek_queued(ctx.session.session_id)
                    if queued and final_text:
                        queue_note = (
                            f"\n\n📬 队列中还有 {len(queued)} 条排队消息，"
                            f"将依次自动处理"
                        )
                        final_text += queue_note
                        # 轻量补充：只发新增片段，renderer 会以 Rule+行形式渲染
                        # 不再 is_final=True 免得生成第二个完整 Panel
                        yield TextComplete(
                            text=queue_note.lstrip("\n"),
                            is_final=False,
                            format="plain",
                            is_amendment=True,
                        )
            except Exception as e:
                logger.debug(f"queue peek 失败: {e}")

            # 附加 artifact 摘要到最终 reply
            artifact_summary = tracker.summary_text() if tracker else ""
            if artifact_summary and final_text and self.depth == 0:
                final_text = final_text + artifact_summary
                # 轻量补充：只发 artifact 新增片段（非 final）
                # 避免旧实现"重新发一个 TextComplete(is_final=True)"
                # 导致 renderer 画出第二个完整 Panel（用户反馈回复两次问题）
                yield TextComplete(
                    text=artifact_summary.lstrip("\n"),
                    is_final=False,
                    format="plain",
                    is_amendment=True,
                )

            # 幻觉式"假完成"检测：
            # 模型有时（尤其是面对复杂任务时）会跳过所有工具调用，
            # 直接输出一段"✅ 完成"的虚构总结。这种回复无法被 tracker
            # 追踪到任何产物，但 LLM 文本里却声称创建了文件 / 跑通了测试。
            # 检测条件：depth==0 + 0 工具调用 + 文本含"完成/创建/✅" 关键词。
            # 命中时附加一条醒目的诚实性警告，让用户知道实际什么也没做。
            try:
                if (self.depth == 0
                        and last_stream_end is not None
                        and last_stream_end.total_tool_calls == 0
                        and final_text
                        and (tracker is None or tracker.is_empty())):
                    # 检查 LLM 是否声称完成
                    claim_keywords = (
                        "✅", "已完成", "已创建", "完成构建", "构建完成",
                        "已搭建", "已实现", "搭建完成", "项目完成", "任务完成",
                        "successfully", "created file", "built", "completed",
                        "done", "finished",
                    )
                    text_lower = final_text.lower()
                    matched = [
                        k for k in claim_keywords
                        if k.lower() in text_lower or k in final_text
                    ]
                    if matched:
                        warn_text = (
                            "⚠ 完整性警告：本轮 0 次工具调用、未创建任何实际文件，"
                            f"但回复声称已完成（命中关键词：{', '.join(matched[:3])}）。\n"
                            "这通常意味着模型直接生成了【假完成】总结，并没有真的执行任务。\n"
                            "建议：发 /retry 重试，或显式要求【先用 task_manage(create) "
                            "拆分步骤，再逐步执行工具】。"
                        )
                        logger.warning(
                            f"[HallucinationCheck] dispatch 完成但 0 工具/0 产物，"
                            f"LLM 仍声称完成。matched={matched[:3]} text_len={len(final_text)}"
                        )
                        yield TextComplete(
                            text=warn_text,
                            is_final=False,
                            format="plain",
                            is_amendment=True,
                        )
            except Exception as e:
                logger.debug(f"hallucination check 失败: {e}")

            # L3 反思：复杂任务成功后异步提取 SKILL.md 草稿
            # 说明：提取动作本身需要一次 LLM 调用，放在后台不阻塞用户；
            #      只有 depth==0 + success + 5+ tool_call 且回复非空时触发
            if (last_stream_end is not None
                    and last_stream_end.success
                    and self.depth == 0
                    and not override):
                try:
                    from arh.runtime.skill_extractor import get_extractor
                    ex = get_extractor()
                    if ex.should_suggest_extraction(
                        total_tool_calls=last_stream_end.total_tool_calls,
                        success=last_stream_end.success,
                        final_reply=final_text,
                    ):
                        # 后台触发，不阻塞主流程
                        import asyncio as _asyncio
                        _asyncio.create_task(self._extract_skill_background(
                            user_query=agent_request.message.content,
                            tool_call_summary=list(tool_call_summary),
                            final_reply=final_text,
                            provider=provider,
                        ))
                        logger.info(
                            f"[SkillExtractor] 已触发后台提取 "
                            f"(tool_calls={last_stream_end.total_tool_calls})"
                        )
                except Exception as e:
                    logger.debug(f"触发 skill 提取失败（忽略）: {e}")

            # 保存到对话历史
            if ctx.session.conversation_id and final_text:
                try:
                    from arh.data.conversation import conversation_manager
                    conversation_manager.add_message(
                        ctx.session.conversation_id,
                        role="user", content=agent_request.message.content,
                    )
                    conversation_manager.add_message(
                        ctx.session.conversation_id,
                        role="assistant", content=final_text,
                    )
                except Exception as e:
                    logger.debug(f"对话历史保存失败: {e}")

        except GeneratorExit:
            # async generator 被外部 close（用户 Ctrl+C / 切会话）：不阻碍清理
            raise
        except Exception as e:
            # 顶层兜底：dispatch_stream 任何未预期异常都通过 ErrorEvent + StreamEnd
            # 流出去，让 UI 渲染错误而不是看到空白回复或 traceback 打穿
            logger.error(
                f"[Runtime {self.runtime_id}] dispatch_stream 未预期异常: {e}",
                exc_info=True,
            )
            from arh.core.stream_events import StreamEnd as _SE
            yield ErrorEvent(
                message=f"内部错误: {type(e).__name__}: {e}",
                stage="dispatch_stream",
            )
            yield _SE(
                total_turns=0, total_tool_calls=0, total_tokens=0, success=False,
            )

        finally:
            reset_artifact_tracker(tracker_token)
            reset_perm_mode(perm_token)
            reset_file_ops(fops_token)
            reset_current_runtime(rt_token)
            reset_current_session(sess_token)
            reset_current_scope(scope_token)
            clear_session_context()
            self._current_abort_scope = None

    # ---- Session Reflection (L2) ----

    async def _extract_skill_background(
        self,
        user_query: str,
        tool_call_summary: List[Dict[str, Any]],
        final_reply: str,
        provider,
    ) -> None:
        """后台执行 L3 skill 提取（不阻塞主 dispatch）

        生成的 SKILL.md 草稿写入 arh/skills/learned/<name>/SKILL.md。
        下次 app 启动时 SkillLoader 会自动加载。
        """
        try:
            from arh.runtime.skill_extractor import SkillExtractor
            ex = SkillExtractor(approval_callback=self._skill_approval_callback)
            extracted = await ex.try_extract(
                user_query=user_query,
                tool_summary=tool_call_summary,
                final_reply=final_reply,
                provider=provider,
            )
            if extracted is None:
                logger.debug("[SkillExtractor] 提取被 LLM 跳过")
                return
            # 审批确认：弹出审批让用户决定是否保存
            approved = await ex.ask_approval(extracted)
            if not approved:
                logger.info(f"[SkillExtractor] 用户拒绝保存 skill '{extracted.name}'")
                return
            path = ex.save(extracted)
            logger.info(
                f"[SkillExtractor] ✓ 已学习新 skill '{extracted.name}' -> {path}"
            )
            # 立即挂载到 SkillLoader（无需重启）
            try:
                from arh.skills.loader import skill_loader
                loaded = skill_loader.load_file(path)
                if loaded:
                    skill_loader.register(loaded)
            except Exception as e:
                logger.debug(f"即时注册 skill 失败（重启后会加载）: {e}")
        except Exception as e:
            logger.debug(f"后台 skill 提取失败: {e}")

    async def reflect_and_close_session(
        self,
        session,
        provider_for_summary: Optional[Any] = None,
    ):
        """L2 反思入口：会话结束时生成总结摘要并持久化

        调用方（CLI /quit / 超时监测）需传入 session + 可选 provider（用于 LLM 总结）。
        若不传 provider，会从 config 自动建一个。

        Returns:
            SessionSummary 或 None
        """
        try:
            from arh.runtime.session_reflector import get_reflector
            from arh.data.conversation import conversation_manager
            from arh.llm.registry import llm_registry
            from arh.core.config import get_config
        except Exception as e:
            logger.debug(f"reflect_and_close_session 导入失败: {e}")
            return None

        reflector = get_reflector()

        # 取完整对话历史
        messages: List[Dict[str, Any]] = []
        try:
            if session.conversation_id:
                messages = conversation_manager.get_history(
                    session.conversation_id, max_turns=200,
                )
        except Exception as e:
            logger.debug(f"get_history 失败: {e}")

        # 若拿不到历史，跳过
        if not messages:
            logger.info(f"[Reflector] session {session.session_id} 无对话历史，跳过总结")
            return None

        # 准备 provider（用于 LLM 总结）
        provider = provider_for_summary
        if provider is None:
            try:
                from arh.core.config import get_effective_llm_config, get_effective_provider_name
                from arh.llm.provider_cache import get_or_build as cached_provider
                effective_provider = get_effective_provider_name()
                effective_cfg = get_effective_llm_config()
                provider_cls = llm_registry.get(effective_provider)
                if provider_cls is not None:
                    provider = cached_provider(effective_provider, effective_cfg, provider_cls)
            except Exception as e:
                logger.debug(f"reflect: provider 构建失败: {e}")
                provider = None

        summary = await reflector.on_session_end(
            session_id=session.session_id,
            user_id=getattr(session, "user_id", "") or "_default",
            channel=getattr(session, "channel", "") or "unknown",
            messages=messages,
            provider=provider,
        )
        return summary

    # ---- SubAgent ----

    async def spawn_subagent(
        self,
        task: str,
        tool_allow: Optional[List[str]] = None,
        tool_deny: Optional[List[str]] = None,
        max_turns: int = 6,
        timeout: float = 300.0,
        persona_id: Optional[str] = None,
        parent_session: Optional[Any] = None,
        system_prompt_override: Optional[str] = None,
    ):
        """Spawn 一个子 Agent 执行任务（延迟导入避免循环引用）

        Args:
            system_prompt_override: 若指定，子 Agent 用此 prompt 而不继承父 prompt

        Returns:
            AgentResponse 对象
        """
        from arh.runtime.subagent import subagent_manager
        return await subagent_manager.spawn(
            parent_runtime=self,
            task=task,
            tool_allow=tool_allow,
            tool_deny=tool_deny,
            max_turns=max_turns,
            timeout=timeout,
            persona_id=persona_id,
            parent_session=parent_session,
            system_prompt_override=system_prompt_override,
        )

    # ---- Checkpoint resume ----

    async def resume(self, task_id: int) -> AgentResponse:
        """从 checkpoint 恢复执行

        Args:
            task_id: 之前保存快照的任务 id

        Returns:
            AgentResponse
        """
        from arh.runtime.checkpoint import checkpoint_store
        snap = checkpoint_store.load(task_id)
        if snap is None:
            return AgentResponse.from_error(f"未找到 task_id={task_id} 的 checkpoint")

        logger.info(
            f"[Runtime {self.runtime_id}] resume task_id={task_id} "
            f"turn={snap.turn} msgs={len(snap.messages)}"
        )

        # 直接用 provider + tool_registry + AgentLoop 恢复 tool 循环，
        # 不重新跑 dispatch_stream 的前置注入（记忆/active task/persona）
        # —— resume 默认 messages 已是 checkpoint 时的完整快照
        from arh.core.agent_loop import AgentLoop
        from arh.tools.registry import tool_registry
        from arh.llm.registry import llm_registry
        from arh.llm.provider_cache import get_or_build as cached_provider
        from arh.core.config import get_effective_llm_config, get_effective_provider_name

        effective_provider = get_effective_provider_name()
        effective_cfg = get_effective_llm_config()
        provider_cls = llm_registry.get(effective_provider)
        if provider_cls is None:
            return AgentResponse.from_error(f"LLM provider {effective_provider} 未注册")
        provider = cached_provider(
            effective_provider, effective_cfg, provider_cls,
        )

        loop = AgentLoop(
            provider=provider,
            tool_registry=tool_registry,
            max_turns=self._default_max_turns,
        )

        try:
            result = await loop.run(
                messages=snap.messages,
                tools=tool_registry.to_api_schemas() if tool_registry.list_tools() else None,
                max_turns=self._default_max_turns,
            )
        except Exception as e:
            logger.error(f"[Runtime] resume 执行失败: {e}", exc_info=True)
            return AgentResponse.from_error(str(e))

        return AgentResponse(
            reply=result.content,
            tool_calls_made=result.tool_calls_made,
            turns=result.turns,
            metadata={"resumed_from_task": task_id},
        )


# ---- 工厂函数 ----

def create_default_runtime(
    adapters: Dict[str, Any] = None,
    interaction_config: Any = None,
    max_turns: int = 10,
) -> AgentRuntime:
    """创建默认 Runtime

    adapters / interaction_config 当前在 dispatch_stream 内通过其它途径获取
    （PermissionMode / SessionStore / contextvar），保留参数仅为兼容老调用方。
    """
    return AgentRuntime(
        runtime_id="default",
        max_turns=max_turns,
    )
