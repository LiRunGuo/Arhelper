"""
SubAgent 管理器 — process内轻量隔离

参考 OpenClaw 's Master-Slave Agent 编排，
supportin AgentRuntime 中 spawn 子 Agent execute隔离task。

设计要点（Python 简化版）：
- 子 Agent isisolated's AgentRuntime instance，shared LLM provider and ToolRegistry
- 子 Agent 默认disable PreDispatchHook（task is结构化指令，无需 NLU 短路）
- 通ed tool_allow/tool_deny 限制子 Agent 'stool权限
- 通ed max_depth=2 防止无限递归
- 用 asyncio.wait_for supporttimeoutcancel

SubAgent not建议做跨process隔离（ed重），仅做 asyncio task级隔离。
"""

import asyncio
import uuid
from typing import Any, List, Optional

from arh.core.logger import get_logger
from arh.gateway.base import UnifiedMessage
from arh.gateway.session_store import SessionInfo
from arh.runtime.agent_runtime import AgentRuntime
from arh.runtime.request import AgentRequest, AgentResponse

logger = get_logger(__name__)

DEFAULT_MAX_DEPTH = 2
DEFAULT_SUBAGENT_TIMEOUT = 300.0  # 5 分钟


class SubAgentError(Exception):
    """SubAgent 相关error"""


class SubAgentManager:
    """SubAgent 管理器

    负责：
    - spawn(): create子 Runtime 并runtask
    - 深度限制（防止无限递归）
    - timeoutcancel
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
        """spawn 一个子 Agent executetask

        Args:
            parent_runtime: 父 Runtime
            task: 子taskdescription（会作为子 Agent 's user message）
            tool_allow: 子 Agent 可用tool白名单
            tool_deny: 子 Agent disabletool黑名单
            max_turns: 子 Agent 最大toolcall轮数
            timeout: 子 Agent executetimeout秒数
            persona_id: 子 Agent 's persona
            parent_session: 父会话info（用于传递 conversation_id）
            system_prompt_override: 子 Agent isolated system prompt（若传入则not继承父）

        Returns:
            AgentResponse，reply fieldis子 Agent 's最终结果

        Raises:
            SubAgentError: 超ed深度限制or其他error
        """
        # 深度check
        if parent_runtime.depth >= self.max_depth:
            raise SubAgentError(
                f"SubAgent 深度超限 (when前 {parent_runtime.depth} >= max {self.max_depth})"
            )

        # generate子 Runtime ID
        sub_id = f"{parent_runtime.runtime_id}.sub-{uuid.uuid4().hex[:6]}"
        logger.info(f"[SubAgent] spawn subagent {sub_id} for task={task[:80]!r}")

        # 构建子 Runtime；默认disable PreDispatchHook
        # （SubAgent task is结构化指令而非用户原始input，
        # not应被 NLU 误识别为 search/topic_research 等意图而短路）
        sub_runtime = AgentRuntime(
            runtime_id=sub_id,
            max_turns=max_turns,
            tool_allow=tool_allow,
            tool_deny=tool_deny,
            parent_runtime=parent_runtime,
            memory_scope="isolated",
            predispatch_hooks=[],  # 显式None链，disable所有短路 hook
        )

        # 构建子 Agent 's request
        #   - 使用父 session 's channel/user_id（memory 上下文一致）
        #   - chat_id 换成新's（避免污染父 conversation）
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
            conversation_id=None,  # 子 Agent notwrite父 conversation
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
                f"[SubAgent] {sub_id} complete tool_calls={response.tool_calls_made} "
                f"turns={response.turns}"
            )
            return response
        except asyncio.TimeoutError:
            logger.warning(f"[SubAgent] {sub_id} timeout ({timeout}s)")
            return AgentResponse.from_error(f"SubAgent executetimeout ({timeout}s)")
        except Exception as e:
            logger.error(f"[SubAgent] {sub_id} executefailed: {e}", exc_info=True)
            return AgentResponse.from_error(str(e))


# globalinstance
subagent_manager = SubAgentManager()
