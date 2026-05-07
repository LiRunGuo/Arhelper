"""
Auto-Compact — 上下文自动压缩

参考 Claude Code 的三层压缩（Auto-compact + Micro-compact + Reactive compact）、
Nanobot 的 Consolidator（token 预算触发压缩）、
OpenHarness 的 AutoCompactState（proactive/reactive 双触发），

实现对话上下文的自动压缩，防止 token 超限。

关键设计：
- token 预算触发：当消息总 token 超过阈值时触发压缩
- 保留关键信息：系统提示 + 最近 N 轮对话 + 工具调用配对
- LLM 摘要旧对话：用 LLM 生成旧对话的摘要
- 工具调用配对完整性：不截断 tool_call/tool_result 配对
"""

import json
from typing import Any, Callable, Dict, List, Optional, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


class AutoCompactor:
    """上下文自动压缩器

    当对话历史超过 token 预算时，自动压缩旧消息。

    使用方式：
        compactor = AutoCompactor(provider=llm_provider, max_tokens=4000)
        compressed = await compactor.compact(messages)
    """

    def __init__(
        self,
        provider=None,
        max_tokens: int = 4000,
        keep_recent_turns: int = 4,
        token_counter: Optional[Callable] = None,
    ):
        """
        Args:
            provider: LLM 提供商实例（用于生成摘要）
            max_tokens: token 预算上限
            keep_recent_turns: 保留最近 N 轮对话不压缩
            token_counter: 自定义 token 计数函数，默认使用字符数估算
        """
        self.provider = provider
        self.max_tokens = max_tokens
        self.keep_recent_turns = keep_recent_turns
        self.token_counter = token_counter or self._default_token_counter

    async def compact(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """压缩对话消息

        策略：
        1. 保留 system 消息和最近 N 轮对话
        2. 对旧消息生成摘要
        3. 用摘要替换旧消息
        4. 保持 tool_call/tool_result 配对完整性

        Args:
            messages: 原始消息列表

        Returns:
            压缩后的消息列表
        """
        if not messages:
            return messages

        # 检查是否需要压缩
        total_tokens = sum(self.token_counter(m) for m in messages)
        if total_tokens <= self.max_tokens:
            return messages

        logger.info(f"Auto-compact 触发: {total_tokens} tokens > {self.max_tokens}")

        # 分离 system 消息
        system_messages = []
        conversation = []
        for msg in messages:
            if msg.get("role") == "system":
                system_messages.append(msg)
            else:
                conversation.append(msg)

        if not conversation:
            return messages

        # 计算需要保留的最近轮数
        recent_messages, old_messages = self._split_messages(conversation)

        if not old_messages:
            return messages

        # 生成旧消息摘要
        summary = await self._summarize(old_messages)
        if not summary:
            # 摘要失败，直接保留原消息
            logger.warning("Auto-compact 摘要生成失败，保留原始消息")
            return messages

        # 构建压缩后的消息列表
        summary_msg = {
            "role": "system",
            "content": f"[对话历史摘要]\n{summary}",
        }
        compressed = system_messages + [summary_msg] + recent_messages

        new_tokens = sum(self.token_counter(m) for m in compressed)
        logger.info(f"Auto-compact 完成: {total_tokens} → {new_tokens} tokens")

        return compressed

    def _split_messages(
        self, messages: List[Dict[str, Any]]
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """将消息分为旧消息和最近消息

        保持 tool_call/tool_result 配对完整性。
        """
        if len(messages) <= self.keep_recent_turns * 2:
            return [], messages

        # 从后向前查找分割点
        split_idx = len(messages)
        turn_count = 0

        for i in range(len(messages) - 1, -1, -1):
            role = messages[i].get("role", "")
            if role == "assistant":
                turn_count += 1
                if turn_count >= self.keep_recent_turns:
                    split_idx = i
                    break

        # 向前调整，确保不截断 tool_call/tool_result 配对
        while split_idx > 0:
            msg = messages[split_idx]
            role = msg.get("role", "")
            # tool_result 不能脱离对应的 assistant tool_call
            if role == "tool":
                split_idx -= 1
            else:
                break

        old = messages[:split_idx]
        recent = messages[split_idx:]
        return recent, old

    async def _summarize(self, messages: List[Dict[str, Any]]) -> Optional[str]:
        """用 LLM 生成旧消息摘要"""
        if not self.provider:
            # 无 LLM provider 时使用简单拼接截断
            return self._simple_summarize(messages)

        try:
            # 构建摘要请求
            text_parts = []
            for msg in messages:
                role = msg.get("role", "")
                content = msg.get("content", "")
                if role and content:
                    text_parts.append(f"[{role}] {content[:500]}")
                # 工具调用信息
                if msg.get("tool_calls"):
                    for tc in msg["tool_calls"]:
                        func = tc.get("function", {})
                        text_parts.append(
                            f"[tool_call] {func.get('name', '')}({func.get('arguments', '')[:200]})"
                        )

            combined = "\n".join(text_parts)
            if len(combined) > 3000:
                combined = combined[:3000] + "..."

            from arh.llm.base import BaseLLMProvider
            response = await self.provider.chat(
                messages=[
                    {
                        "role": "system",
                        "content": "你是一个对话摘要助手。请将以下对话历史压缩为简洁的摘要，保留关键信息和决策。",
                    },
                    {
                        "role": "user",
                        "content": f"请将以下对话历史压缩为200字以内的摘要：\n\n{combined}",
                    },
                ],
                temperature=0.3,
                max_tokens=300,
            )
            return response.content

        except Exception as e:
            logger.error(f"摘要生成失败: {e}", exc_info=True)
            return None

    def _simple_summarize(self, messages: List[Dict[str, Any]]) -> str:
        """简单摘要（无 LLM 时的降级方案）"""
        parts = []
        for msg in messages:
            role = msg.get("role", "")
            content = msg.get("content", "")
            if role in ("user", "assistant") and content:
                parts.append(f"{role}: {content[:100]}...")
        return "之前的对话涉及：\n" + "\n".join(parts[:5])

    @staticmethod
    def _default_token_counter(message: Dict[str, Any]) -> int:
        """默认 token 计数（字符数 / 4 估算）"""
        content = message.get("content", "")
        if isinstance(content, str):
            return len(content) // 4
        return 0
