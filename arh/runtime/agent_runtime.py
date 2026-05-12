"""
AgentRuntime - Agent runtime

Reference OpenClaw's Agent Runtime layered design, encapsulating a complete execution environment for an Agent:
- AgentLoop (LLM tool call loop)
- ToolRegistry (tool registry)
- Memory / Persona / Conversation (context and memory)
- PreDispatchHook (short-circuit chain before LLM call: plugin / NLU intent)

API:
- dispatch(request) -> str: compatibility interface, returns reply text after running complete flow
- dispatch_stream(request) -> AsyncIterator[StreamEvent]: streaming main entry, all functionality implemented here
- execute(request) -> AgentResponse: equivalent to dispatch_stream + aggregate results

Historical changes:
- v0: single file main loop
- v1: introduced Pipeline 8 stages (NLU/Plugin/Intent/Memory/LLMChat/.../Respond)
- v2 (this version): Pipeline deprecated, dispatch_stream is the only engine;
  original Pipeline's Plugin / NLU / Intent short-circuit logic migrated to PreDispatchHook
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
    """Agent runtime
    
    dispatch_stream is the only engine; all paths (streaming / non-streaming / SubAgent) share it.
    
    Usage:
        runtime = AgentRuntime(runtime_id="default", max_turns=30)
        async for ev in runtime.dispatch_stream(request):
            ...
        # or non-streaming:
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
            runtime_id: Runtime instance标识
            max_turns: 最大toolcall轮数
            tool_allow: tool白名单（None=not限制）
            tool_deny: tool黑名单
            parent_runtime: 父 Runtime（SubAgent 场景）
            memory_scope: "shared"（shared父 memory）| "isolated"（isolated memory）
            predispatch_hooks: LLM call前'sshort-circuit hook 链（None=用默认链）
        """
        self.runtime_id = runtime_id
        self._default_max_turns = max_turns
        self._default_tool_allow = tool_allow
        self._default_tool_deny = tool_deny
        self._parent = parent_runtime
        self._memory_scope = memory_scope
        self._current_abort_scope = None  # Phase O: 暴露给外部 CLI interrupt
        # Skill 审批回调：async fn(ExtractedSkill) -> bool
        # 由外部（如 CLI adapter）通ed set_skill_approval_callback set
        self._skill_approval_callback = None
        # when前活跃's provider instance + 元info（由 switch_model update）
        self._active_provider = None       # BaseLLMProvider instance
        self._active_provider_id = ""      # provider id（如 "anthropic"）
        self._active_model_id = ""         # model id（如 "claude-sonnet-4-20250514"）
        # PreDispatchHook 链（LLM call前'sshort-circuit逻辑：插件分发 / NLU 意图）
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
        """替换when前活跃's provider instance（模型切换后call）

        让下一次 dispatch/dispatch_stream 使用新's provider，
        而not需要重启 AgentRuntime。

        Args:
            new_provider: BaseLLMProvider 子classinstance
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
        """when前活跃's provider instance"""
        return self._active_provider

    @property
    def active_provider_id(self) -> str:
        """when前活跃's provider id"""
        return self._active_provider_id

    @property
    def active_model_id(self) -> str:
        """when前活跃's model id"""
        return self._active_model_id

    def set_skill_approval_callback(self, callback) -> None:
        """set Skill 提取's审批回调

        Args:
            callback: async fn(ExtractedSkill) -> bool
                      True=用户confirmsave，False=拒绝
        """
        self._skill_approval_callback = callback

    def add_predispatch_hook(self, hook: Callable) -> None:
        """追加一个 PreDispatchHook to链尾

        hook sign：`async (message, session) -> Optional[str]`
        return str 即short-circuit（dispatch_stream 直接 yield 该 reply 并end）。
        """
        self._predispatch_hooks.append(hook)

    @property
    def depth(self) -> int:
        """when前 Runtime in SubAgent 树中's深度"""
        if self._parent is None:
            return 0
        return self._parent.depth + 1

    # ---- 对外主入口 ----

    async def dispatch(self, request: Any) -> str:
        """process一次request

        兼容两种call方式：
        1. Gateway 风格：request is dict {"message": UnifiedMessage, "session": SessionInfo}
        2. Runtime 风格：request is AgentRequest instance

        return纯文本 reply（Gateway 需要 str），AgentResponse 详情通edlog记录。
        """
        # 归一化to AgentRequest
        if isinstance(request, AgentRequest):
            agent_request = request
        elif isinstance(request, dict):
            message = request.get("message")
            session = request.get("session")
            if message is None or session is None:
                logger.error(f"[Runtime {self.runtime_id}] 无效 request: {request}")
                return "Invalid request"
            agent_request = AgentRequest(message=message, session=session)
        else:
            logger.error(f"[Runtime {self.runtime_id}] Unsupported request type: {type(request)}")
            return "Unsupported request type"

        response = await self.execute(agent_request)
        return response.reply

    async def execute(self, request: AgentRequest) -> AgentResponse:
        """execute一次 AgentRequest，return AgentResponse

        实现：跑 dispatch_stream 并聚合事件，避免with流式path出现row为分歧。
        历史上这里走'sisisolated's Pipeline → LLMChatStage → AgentLoop path，
        但 dispatch_stream 已经实现所有功能（MemoryInject / ContextEngine /
        Active task / SessionReflector / SkillExtractor / Hallucination check / ...），
        isolated Pipeline not仅is死代码，而且 fallback / 自动 provider 切换 / artifact tracker
        等关key能力 Pipeline path完全没有。统一to dispatch_stream 后两条pathrow为一致。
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
                    # artifact 摘要 / 幻觉warning / queue 提示 等附加片段
                    artifact_amendments.append(ev.text)

        if last_error and not final_text:
            return AgentResponse.from_error(last_error)

        # 把 amendments 拼回 reply（dispatch_stream 内部已经拼to final_text，
        # 这里拼接is为兼容历史call方期望"reply 包含全部output"'s语义）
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
        """根据 request + Runtime 默认value构建 RuntimeContext"""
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

    # ---- 流式interface ----

    async def dispatch_stream(self, request: Any) -> AsyncIterator[StreamEvent]:
        """流式版 dispatch — yield StreamEvent

        when前实现：直接走 AgentLoop.run_stream，skip Pipeline 's NLU/Plugin/IntentHandle。
        优势：低延迟、事件颗粒度高
        劣势：skip插件/意图分发（适用于以tool为主's对话）

        若需要走完整 Pipeline，请用 dispatch()。
        """
        # 归一化
        if isinstance(request, AgentRequest):
            agent_request = request
        elif isinstance(request, dict):
            message = request.get("message")
            session = request.get("session")
            if message is None or session is None:
                yield ErrorEvent(message="Invalid request", stage="dispatch_stream")
                return
            agent_request = AgentRequest(message=message, session=session)
        else:
            yield ErrorEvent(message=f"Unsupported request type: {type(request)}", stage="dispatch_stream")
            return

        ctx = self._build_context(agent_request)

        # Inject contextvars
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
        # PermissionMode：from session 持久化statusinitialization（旧 PlanModeGate 双轨已废弃，统一to此）
        perm_state, perm_token = init_perm_mode(session_id=ctx.session.session_id)
        tracker, tracker_token = init_artifact_tracker()
        abort_scope = AbortScope(name=f"dispatch-{ctx.session.session_id}")
        scope_token = set_current_scope(abort_scope)
        self._current_abort_scope = abort_scope  # 暴露给外部（CLI Ctrl+C 可调）

        # set session context，让本次 dispatch 期间's所有log都带 [session_id] 标签
        from arh.core.logger import set_session_context, clear_session_context
        set_session_context(ctx.session.session_id)

        # 默认not进 plan（align Claude Code）：LLM 自rowdetermine复杂度决定isnot enter_plan_mode
        # 仅when用户之前显式 /mode plan 切换to plan 后保持
        if perm_state.mode == PermissionMode.PLAN:
            yield PlanModeEnter(
                reason=f"Currently in Plan mode ({perm_state.plan_reason or 'User switched'}), "
                       f"write tools will be blocked. LLM needs to call exit_plan_mode to request approval."
            )

        # ---- PreDispatchHook short-circuit：插件 + NLU 意图，命中则skip LLM ----
        # 仅in主 Agent (depth=0) 跑 hook；SubAgent / system级request绕开
        if self.depth == 0 and not getattr(agent_request, "system_prompt_override", None):
            try:
                from arh.runtime.predispatch import run_hooks
                short_circuit_reply = await run_hooks(
                    self._predispatch_hooks,
                    agent_request.message,
                    agent_request.session,
                )
            except Exception as e:
                logger.debug(f"PreDispatchHook 整体exception（已吞）: {e}")
                short_circuit_reply = None

            if short_circuit_reply is not None:
                # 命中short-circuit：发最小事件流，end dispatch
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
                # save对话历史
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
                        logger.debug(f"short-circuit reply 历史savefailed: {e}")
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

        # L2 反思：标记会话start
        try:
            from arh.runtime.session_reflector import get_reflector
            get_reflector().on_session_start(ctx.session.session_id)
        except Exception as e:
            logger.debug(f"session_reflector on_session_start failed: {e}")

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
            # 关key：应用 RuntimeOverride，让 /llm set model=xxx 立刻生效
            # （not能直接 config.llm.model_dump()，那is基础confignot含 override）
            effective_llm = get_effective_llm_config()
            effective_provider_name = get_effective_provider_name()

            # 优先使用 swap_provider() 注入's provider（模型切换后生效）
            if self._active_provider is not None:
                provider = self._active_provider
                active_provider_name = self._active_provider_id or config.llm.provider
            else:
                provider_cls = llm_registry.get(effective_provider_name)
                if provider_cls is None:
                    yield ErrorEvent(message=f"LLM provider {effective_provider_name} not registered", stage="dispatch_stream")
                    return

                # P1.5: 智能 Provider 选择
                # - 主 provider 明确 auth_failed → 降级（key 错notretry）
                # - unreachable 可能is瞬时网络故障，让 LLM call自己去尝试 + retry
                # - 无健康替代时not盲目降级（避免切to没装模型's ollama）
                # 同时：相同config下复用 ProviderCache cache'sinstance（消除每轮重建 httpx Client）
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
                                    f"status为 {primary_info.health_status}，自动切换to {alt.name}"
                                )
                                active_provider_name = alt.name
                                # 用替代 provider 'sconfig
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
                                f"[Provider] 主 provider 认证failed但无健康替代，"
                                f"仍用 {effective_provider_name}（会报 auth 错）"
                            )
                            provider = cached_provider(
                                effective_provider_name, effective_llm, provider_cls,
                            )
                    else:
                        # not降级（healthy/unknown/unreachable 都直接用主 provider）
                        if primary_info and primary_info.health_status == "unreachable":
                            logger.info(
                                f"[Provider] 主 provider {effective_provider_name} 探测为 unreachable，"
                                f"但仍尝试call（可能is探测瞬时故障or探测端点差异）"
                            )
                        provider = cached_provider(
                            effective_provider_name, effective_llm, provider_cls,
                        )
                except Exception as e:
                    logger.debug(f"Provider 健康checkfailed（ignore）: {e}")
                    provider = cached_provider(
                        effective_provider_name, effective_llm, provider_cls,
                    )

            # tool
            if not tool_registry.list_tools():
                tool_registry.auto_discover()
            tools = tool_registry.to_api_schemas()

            # system prompt
            # if AgentRequest 指定 system_prompt_override（如 SubAgent），直接用
            override = getattr(agent_request, "system_prompt_override", None)
            if override:
                base_system_prompt = override
                logger.info("[SystemPrompt] 使用 system_prompt_override（SubAgent 场景）")
            else:
                # parse persona（按 conversation.persona_id；没有则默认）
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
                    logger.debug(f"persona parsefailed: {e}")

                cb = ContextBuilder()
                base_system_prompt = cb.build(
                    tools=tools,
                    persona_prompt=persona_prompt_text,
                    channel=agent_request.message.channel,
                )

            # Phase L: dynamic记忆召回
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
                logger.debug(f"记忆召回failed: {e}")
                system_prompt = base_system_prompt

            # 修正 2: 注入when前 session 未completetask（跨轮/跨会话）
            # 注意：严格按 session_id filter；同时限制"最近 24 小时内"以避免
            # 历史 session 残留task永久污染（防御性，session_id 已修复后还要's兜底）
            try:
                from arh.runtime.task_store import task_store
                import time as _time
                _ttl_seconds = 24 * 3600   # 一天前's task not再注入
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
                # filter：只保留 created_at 较新's task
                def _fresh(t):
                    ts = getattr(t, "created_at", 0) or 0
                    return ts >= _cutoff

                active_tasks = [t for t in (in_progress_tasks + pending_tasks) if _fresh(t)]
                stale_count = (
                    len(in_progress_tasks) + len(pending_tasks) - len(active_tasks)
                )
                if stale_count > 0:
                    logger.info(
                        f"[ActiveTasks] filter掉 {stale_count} 条 >24h 'sed期task"
                    )

                if active_tasks:
                    lines = ["\n\n## 📋 会话未completetask（上次遗留，请先决定isnotcontinue）\n"]
                    for t in active_tasks:
                        emoji = "🔄" if t.status == "in_progress" else "⏳"
                        lines.append(f"- {emoji} **#{t.id}** [{t.status}] {t.subject}")
                        if t.description:
                            lines.append(f"  _{t.description[:120]}_")
                    lines.append("")
                    lines.append(
                        "**用户新发消息后，请determine**：\n"
                        "1) if用户显式要求continue这些task，用 `task_manage(update, status=in_progress)` 接ing干\n"
                        "2) ifis全新话题，用 `task_manage(update, status=deleted)` 清理ed期 task\n"
                        "3) not要False装这些 task 已complete"
                    )
                    system_prompt = system_prompt + "\n".join(lines)
                    logger.info(f"[ActiveTasks] 注入 {len(active_tasks)} 个未completetaskto prompt")
            except Exception as e:
                logger.debug(f"注入未completetaskfailed: {e}")

            # L2 反思：注入上次 session 's未complete摘要（若有）
            # 仅in主 Agent（depth=0）且notis override prompt（子 Agent）场景触发
            try:
                if self.depth == 0 and not override:
                    from arh.runtime.session_reflector import (
                        get_reflector, SESSION_HANDOFF_PREFIX,
                    )
                    user_id = getattr(ctx.session, "user_id", "") or "_default"
                    channel = getattr(ctx.session, "channel", "")
                    # 只找"not同于when前 session"'s最近总结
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
                logger.debug(f"session handoff 注入failed: {e}")

            # 注入环境info（python 解释器、可用包、workspace）
            # 解决"LLM 反复试 python/python3/.venv/python 才找对解释器"问题
            try:
                if self.depth == 0 and not override:
                    from arh.runtime.env_snapshot import get_snapshot
                    snap = get_snapshot()
                    if snap is not None:
                        system_prompt = system_prompt + "\n\n" + snap.to_prompt_block()
            except Exception as e:
                logger.debug(f"env_snapshot 注入failed: {e}")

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

            # 读 provider 's model_context_window（若已知），让compress按比例触发
            # 参考 hermes-agent compression.threshold=0.5
            model_window = getattr(provider, "context_window", 0) or 0
            if not model_window:
                # 尝试from ProviderDef / models.dev catalog get
                try:
                    from arh.llm.providers_def import resolve_provider_full
                    pdef = resolve_provider_full(config.llm.provider)
                    if pdef is not None:
                        model_name = config.llm.model
                        # 先from models.dev find
                        from arh.llm.models_catalog import get_model_info, find_model
                        info = get_model_info(pdef.id, model_name)
                        if info is None:
                            info = find_model(model_name)
                        if info is not None:
                            model_window = info.context_length or 0
                    # 兜底：from config 读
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

            # 把 context_engine 's compact function包装成 AgentLoop 's compact_callback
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
            last_stream_end = None  # 记下本次 dispatch 's StreamEnd 以便 reflector 统计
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
                # 转发暂存's Compaction 事件
                while compact_event_holder:
                    yield compact_event_holder.pop(0)

                # 监听to exit_plan_mode toolcomplete → 发 PlanModeExit 事件
                # 通ed比较toolcomplete前后's PermissionMode status：
                #   complete前 PLAN，complete后非 PLAN  → 用户批准，发 PlanModeExit
                from arh.core.stream_events import (
                    ToolCallComplete, ToolCallError, ToolCallStart, StreamEnd,
                )
                if (isinstance(ev, ToolCallComplete)
                        and ev.tool_name == "exit_plan_mode"):
                    # exit_plan_mode tool内部已切换 PermissionMode；
                    # 这里读最新statusdetermineisnotTrue'sfrom PLAN 切出
                    cur_state = get_perm_state(ctx.session.session_id)
                    if cur_state.mode != PermissionMode.PLAN:
                        yield PlanModeExit(
                            plan_summary=cur_state.approved_plan_summary or ""
                        )
                if isinstance(ev, StreamEnd):
                    last_stream_end = ev
                # 收集toolcall摘要供 L3 使用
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
                    # 找to对应call，标记failed
                    for t in reversed(tool_call_summary):
                        if t["name"] == ev.tool_name and t.get("success"):
                            t["success"] = False
                            break
                yield ev
                if isinstance(ev, TextComplete) and ev.is_final:
                    final_text = ev.text

            # L2 反思：累加本次 dispatch 's统计to session 级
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
                    logger.debug(f"session_reflector on_dispatch_end failed: {e}")

            # /queue 消费：本 dispatch end后看queueisnot有 prompt，有就放to user message 提示 LLM
            # 注意：True正"自动发起新 dispatch"'s逻辑in CLI 层（gateway 通知 adapter）
            try:
                if self.depth == 0:
                    from arh.runtime.interaction_buffer import peek_queued
                    queued = peek_queued(ctx.session.session_id)
                    if queued and final_text:
                        queue_note = (
                            f"\n\n📬 queue中还有 {len(queued)} 条排队消息，"
                            f"将依次自动process"
                        )
                        final_text += queue_note
                        # 轻量补充：只发新增片段，renderer 会以 Rule+row形式渲染
                        # not再 is_final=True 免得generate第二个完整 Panel
                        yield TextComplete(
                            text=queue_note.lstrip("\n"),
                            is_final=False,
                            format="plain",
                            is_amendment=True,
                        )
            except Exception as e:
                logger.debug(f"queue peek failed: {e}")

            # 附加 artifact 摘要to最终 reply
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

            # Hallucination / false completion detection:
            # Sometimes the model skips all tool calls and outputs a fabricated "✅ completed" summary.
            # This cannot be tracked to any real artifact, but the LLM text claims files were created / tests passed.
            # Detection condition: depth==0 + 0 tool calls + text contains completion keywords + no tracked artifacts.
            # When detected, append a prominent integrity warning so the user knows nothing was actually done.
            try:
                if (self.depth == 0
                        and last_stream_end is not None
                        and last_stream_end.total_tool_calls == 0
                        and final_text
                        and (tracker is None or tracker.is_empty())):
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
                            "Integrity warning: 0 tool calls were made and no files were created, "
                            f"but the response claims completion (matched keywords: {', '.join(matched[:3])}).\n"
                            "This usually means the model generated a fabricated summary without actually executing the task.\n"
                            "Suggestion: send /retry, or explicitly request step-by-step execution with task_manage(create)."
                        )
                        logger.warning(
                            f"[HallucinationCheck] dispatch complete with 0 tool calls / 0 artifacts, "
                            f"but LLM claims completion. matched={matched[:3]} text_len={len(final_text)}"
                        )
                        yield TextComplete(
                            text=warn_text,
                            is_final=False,
                            format="plain",
                            is_amendment=True,
                        )
            except Exception as e:
                logger.debug(f"hallucination check failed: {e}")

            # L3 反思：复杂tasksuccess后async提取 SKILL.md 草稿
            # 说明：提取动作本身需要一次 LLM call，放in后台not阻塞用户；
            #      只有 depth==0 + success + 5+ tool_call 且回复非None时触发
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
                        # 后台触发，not阻塞主流程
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
                    logger.debug(f"触发 skill 提取failed（ignore）: {e}")

            # saveto对话历史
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
                    logger.debug(f"对话历史savefailed: {e}")

        except GeneratorExit:
            # async generator 被外部 close（用户 Ctrl+C / 切会话）：not阻碍清理
            raise
        except Exception as e:
            # 顶层兜底：dispatch_stream 任何未预期exception都通ed ErrorEvent + StreamEnd
            # 流出去，让 UI 渲染error而notis看toNone白回复or traceback 打穿
            logger.error(
                f"[Runtime {self.runtime_id}] dispatch_stream 未预期exception: {e}",
                exc_info=True,
            )
            from arh.core.stream_events import StreamEnd as _SE
            yield ErrorEvent(
                message=f"内部error: {type(e).__name__}: {e}",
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
        """后台execute L3 skill 提取（not阻塞主 dispatch）

        generate's SKILL.md 草稿write arh/skills/learned/<name>/SKILL.md。
        下次 app start时 SkillLoader 会自动load。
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
                logger.debug("[SkillExtractor] 提取被 LLM skip")
                return
            # 审批confirm：弹出审批让用户决定isnotsave
            approved = await ex.ask_approval(extracted)
            if not approved:
                logger.info(f"[SkillExtractor] 用户拒绝save skill '{extracted.name}'")
                return
            path = ex.save(extracted)
            logger.info(
                f"[SkillExtractor] ✓ 已学习新 skill '{extracted.name}' -> {path}"
            )
            # 立即挂载to SkillLoader（无需重启）
            try:
                from arh.skills.loader import skill_loader
                loaded = skill_loader.load_file(path)
                if loaded:
                    skill_loader.register(loaded)
            except Exception as e:
                logger.debug(f"即时注册 skill failed（重启后会load）: {e}")
        except Exception as e:
            logger.debug(f"后台 skill 提取failed: {e}")

    async def reflect_and_close_session(
        self,
        session,
        provider_for_summary: Optional[Any] = None,
    ):
        """L2 反思入口：会话end时generate总结摘要并持久化

        call方（CLI /quit / timeout监测）需传入 session + optional provider（用于 LLM 总结）。
        若not传 provider，会from config 自动建一个。

        Returns:
            SessionSummary or None
        """
        try:
            from arh.runtime.session_reflector import get_reflector
            from arh.data.conversation import conversation_manager
            from arh.llm.registry import llm_registry
            from arh.core.config import get_config
        except Exception as e:
            logger.debug(f"reflect_and_close_session 导入failed: {e}")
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
            logger.debug(f"get_history failed: {e}")

        # 若拿notto历史，skip
        if not messages:
            logger.info(f"[Reflector] session {session.session_id} 无对话历史，skip总结")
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
                logger.debug(f"reflect: provider 构建failed: {e}")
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
        progress_callback: Optional[Any] = None,
    ):
        """Spawn a child Agent to execute a task (lazy import to avoid circular reference)

        Args:
            system_prompt_override: If specified, child Agent uses this prompt instead of inheriting parent
            progress_callback: Optional callback invoked with progress dict on each turn

        Returns:
            AgentResponse object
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
            progress_callback=progress_callback,
        )

    # ---- Checkpoint resume ----

    async def resume(self, task_id: int) -> AgentResponse:
        """from checkpoint resumeexecute

        Args:
            task_id: 之前save快照'stask id

        Returns:
            AgentResponse
        """
        from arh.runtime.checkpoint import checkpoint_store
        snap = checkpoint_store.load(task_id)
        if snap is None:
            return AgentResponse.from_error(f"Checkpoint for task_id={task_id} not found")

        logger.info(
            f"[Runtime {self.runtime_id}] resume task_id={task_id} "
            f"turn={snap.turn} msgs={len(snap.messages)}"
        )

        # 直接用 provider + tool_registry + AgentLoop resume tool loop，
        # not重新跑 dispatch_stream 's前置注入（记忆/active task/persona）
        # —— resume 默认 messages 已is checkpoint 时's完整快照
        from arh.core.agent_loop import AgentLoop
        from arh.tools.registry import tool_registry
        from arh.llm.registry import llm_registry
        from arh.llm.provider_cache import get_or_build as cached_provider
        from arh.core.config import get_effective_llm_config, get_effective_provider_name

        effective_provider = get_effective_provider_name()
        effective_cfg = get_effective_llm_config()
        provider_cls = llm_registry.get(effective_provider)
        if provider_cls is None:
            return AgentResponse.from_error(f"LLM provider {effective_provider} not registered")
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
            logger.error(f"[Runtime] resume executefailed: {e}", exc_info=True)
            return AgentResponse.from_error(str(e))

        return AgentResponse(
            reply=result.content,
            tool_calls_made=result.tool_calls_made,
            turns=result.turns,
            metadata={"resumed_from_task": task_id},
        )


# ---- 工厂function ----

def create_default_runtime(
    adapters: Dict[str, Any] = None,
    interaction_config: Any = None,
    max_turns: int = 10,
) -> AgentRuntime:
    """create默认 Runtime

    adapters / interaction_config when前in dispatch_stream 内通ed其它途径get
    （PermissionMode / SessionStore / contextvar），保留parameter仅为兼容老call方。
    """
    return AgentRuntime(
        runtime_id="default",
        max_turns=max_turns,
    )
