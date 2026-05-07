"""
SubAgent 管理器 — 进程内轻量隔离

参考 OpenClaw 的 Master-Slave Agent 编排，
支持在 AgentRuntime 中 spawn 子 Agent 执行隔离任务。

设计要点（Python 简化版）：
- 子 Agent 是独立的 AgentRuntime 实例，共享 LLM provider 和 ToolRegistry
- 子 Agent 有独立的 Pipeline 实例（其实是复用同一套 Stage，但独立的 Pipeline 对象）
- 通过 tool_allow/tool_deny 限制子 Agent 的工具权限
- 通过 max_depth=2 防止无限递归
- 用 asyncio.wait_for 支持超时取消

SubAgent 不建议做跨进程隔离（过重），仅做 asyncio 任务级隔离。
"""

import asyncio
import uuid
from typing import Any, List, Optional

from arh.core.logger import get_logger
from arh.core.pipeline import create_full_pipeline
from arh.core.pipeline.core import Pipeline, LLMChatStage
from arh.gateway.base import UnifiedMessage
from arh.gateway.session_store import SessionInfo
from arh.runtime.agent_runtime import AgentRuntime
from arh.runtime.request import AgentRequest, AgentResponse

logger = get_logger(__name__)

DEFAULT_MAX_DEPTH = 2
DEFAULT_SUBAGENT_TIMEOUT = 300.0  # 5 分钟


def _create_subagent_pipeline() -> Pipeline:
    """SubAgent 专用 Pipeline：仅 LLMChat 一个 Stage

    跳过 NLU/IntentHandle/PluginDispatch/MemoryInject/ResultDecorate/Respond，
    避免子 Agent 的 task prompt 被误识别为 search 意图等。

    SubAgent 的输入是结构化任务指令（来自 spawn_subagent 工具或 skill 模板），
    不需要做用户消息分流，直接进 LLM + 工具循环即可。
    """
    pipe = Pipeline()
    pipe.add_stage(LLMChatStage())
    return pipe


class SubAgentError(Exception):
    """SubAgent 相关错误"""


class SubAgentManager:
    """SubAgent 管理器

    负责：
    - spawn(): 创建子 Runtime 并运行任务
    - 深度限制（防止无限递归）
    - 超时取消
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
    ) -> AgentResponse:
        """spawn 一个子 Agent 执行任务

        Args:
            parent_runtime: 父 Runtime
            task: 子任务描述（会作为子 Agent 的 user message）
            tool_allow: 子 Agent 可用工具白名单
            tool_deny: 子 Agent 禁用工具黑名单
            max_turns: 子 Agent 最大工具调用轮数
            timeout: 子 Agent 执行超时秒数
            persona_id: 子 Agent 的 persona
            parent_session: 父会话信息（用于传递 conversation_id）
            system_prompt_override: 子 Agent 独立 system prompt（若传入则不继承父）

        Returns:
            AgentResponse，reply 字段是子 Agent 的最终结果

        Raises:
            SubAgentError: 超过深度限制或其他错误
        """
        # 深度检查
        if parent_runtime.depth >= self.max_depth:
            raise SubAgentError(
                f"SubAgent 深度超限 (当前 {parent_runtime.depth} >= max {self.max_depth})"
            )

        # 生成子 Runtime ID
        sub_id = f"{parent_runtime.runtime_id}.sub-{uuid.uuid4().hex[:6]}"
        logger.info(f"[SubAgent] spawn subagent {sub_id} for task={task[:80]!r}")

        # 创建子 Pipeline：精简版，跳过 NLU/IntentHandle/PluginDispatch
        # 因为 SubAgent 的 task 是结构化指令而非用户原始输入，
        # 不需要意图识别（否则 prompt 会被错误解析为 search 意图等）
        sub_pipeline = _create_subagent_pipeline()

        # 构建子 Runtime
        sub_runtime = AgentRuntime(
            runtime_id=sub_id,
            pipeline=sub_pipeline,
            max_turns=max_turns,
            tool_allow=tool_allow,
            tool_deny=tool_deny,
            parent_runtime=parent_runtime,
            memory_scope="isolated",
        )

        # 构建子 Agent 的 request
        #   - 使用父 session 的 channel/user_id（memory 上下文一致）
        #   - chat_id 换成新的（避免污染父 conversation）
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
            conversation_id=None,  # 子 Agent 不写入父 conversation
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
            response = await asyncio.wait_for(
                sub_runtime.execute(sub_request),
                timeout=timeout,
            )
            logger.info(
                f"[SubAgent] {sub_id} 完成 tool_calls={response.tool_calls_made} "
                f"turns={response.turns}"
            )
            return response
        except asyncio.TimeoutError:
            logger.warning(f"[SubAgent] {sub_id} 超时 ({timeout}s)")
            return AgentResponse.from_error(f"SubAgent 执行超时 ({timeout}s)")
        except Exception as e:
            logger.error(f"[SubAgent] {sub_id} 执行失败: {e}", exc_info=True)
            return AgentResponse.from_error(str(e))


# 全局实例
subagent_manager = SubAgentManager()
