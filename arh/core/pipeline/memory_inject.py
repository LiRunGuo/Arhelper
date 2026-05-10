"""
MemoryInjectStage — 记忆注入

在 LLM 调用前，将相关记忆上下文注入到 PipelineEvent.metadata 中，
供 LLMChatStage 构建消息时使用。

注入内容：
1. PersistentMemory — 用户长期偏好、项目信息
2. SessionMemory — 当前会话的短期工作记忆
3. Worklog — 操作日志

注入方式：
将记忆格式化为文本，放入 event.metadata["memory_context"]，
LLMChatStage 在构建 messages 时追加到 system_prompt 末尾。
"""

from arh.core.logger import get_logger
from arh.core.pipeline import BaseStage, PipelineEvent

logger = get_logger(__name__)


class MemoryInjectStage(BaseStage):
    """记忆注入 Stage

    在 LLM 调用前注入记忆上下文，使 LLM 能够感知用户的长期偏好和当前会话状态。
    """

    def __init__(self, max_memory_tokens: int = 500):
        self.max_memory_tokens = max_memory_tokens

    async def process(self, event: PipelineEvent) -> bool:
        """注入记忆上下文到 event.metadata"""
        from arh.interaction.memory import memory_manager

        user_id = event.message.user_id
        session_id = event.message.unified_msg_origin

        memory_parts = []

        # 1. 注入持久记忆（使用 BM25 召回，与 Stream 路径统一）
        try:
            from arh.interaction.memory_recall import recall_relevant
            recalled = recall_relevant(event.message.content, top_k=3)
            if recalled:
                recall_text = "\n\n".join(r.to_prompt_section() for r in recalled)
                memory_parts.append(f"[用户记忆]\n{recall_text}")
            else:
                # BM25 无结果时回退到 keyword 搜索
                context = memory_manager.get_relevant_context(
                    query=event.message.content,
                    user_id=user_id,
                )
                if context:
                    memory_parts.append(f"[用户记忆]\n{context}")
        except Exception as e:
            logger.debug(f"注入持久记忆失败: {e}")
            # 回退
            try:
                context = memory_manager.get_relevant_context(
                    query=event.message.content,
                    user_id=user_id,
                )
                if context:
                    memory_parts.append(f"[用户记忆]\n{context}")
            except Exception:
                pass

        # 2. 注入会话记忆（短期工作记忆）
        try:
            session_mem = memory_manager.get_session_memory(session_id)
            if session_mem:
                context_str = session_mem.to_context_string()
                if context_str:
                    memory_parts.append(f"[会话上下文]\n{context_str}")
        except Exception as e:
            logger.debug(f"注入会话记忆失败: {e}")

        # 合并记忆上下文
        if memory_parts:
            memory_context = "\n\n".join(memory_parts)
            # 简单截断（避免超出 token 限制）
            if len(memory_context) > self.max_memory_tokens * 2:
                memory_context = memory_context[:self.max_memory_tokens * 2] + "\n..."
            event.metadata["memory_context"] = memory_context
            logger.debug(f"注入记忆上下文: {len(memory_context)} 字符")

        return True
