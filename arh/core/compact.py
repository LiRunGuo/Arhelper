"""
Auto-Compact — 上下文自动compress

参考 Claude Code 's三层compress（Auto-compact + Micro-compact + Reactive compact）、
Nanobot 's Consolidator（token 预算触发compress）、
OpenHarness 's AutoCompactState（proactive/reactive 双触发），

实现对话上下文's自动compress，防止 token 超限。

关key设计：
- token 预算触发：when消息总 token 超ed阈value时触发compress
- 保留关keyinfo：system提示 + 最近 N 轮对话 + toolcall配对
- LLM 摘要旧对话：用 LLM generate旧对话's摘要
- toolcall配对完整性：not截断 tool_call/tool_result 配对
"""

import json
from typing import Any, Callable, Dict, List, Optional, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


class AutoCompactor:
    """上下文自动compress器

    when对话历史超ed token 预算时，自动compress旧消息。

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
            provider: LLM 提供商instance（用于generate摘要）
            max_tokens: token 预算上限
            keep_recent_turns: 保留最近 N 轮对话notcompress
            token_counter: 自定义 token 计数function，默认使用字符数估算
        """
        self.provider = provider
        self.max_tokens = max_tokens
        self.keep_recent_turns = keep_recent_turns
        self.token_counter = token_counter or self._default_token_counter

    async def compact(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """compress对话消息

        策略：
        1. 保留 system 消息and最近 N 轮对话
        2. 对旧消息generate摘要
        3. 用摘要替换旧消息
        4. 保持 tool_call/tool_result 配对完整性

        Args:
            messages: 原始消息columntable

        Returns:
            compress后's消息columntable
        """
        if not messages:
            return messages

        # checkisnot需要compress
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

        # calculate需要保留's最近轮数
        recent_messages, old_messages = self._split_messages(conversation)

        if not old_messages:
            return messages

        # generate旧消息摘要
        summary = await self._summarize(old_messages)
        if not summary:
            # 摘要failed，直接保留原消息
            logger.warning("Auto-compact 摘要generatefailed，保留原始消息")
            return messages

        # 构建compress后's消息columntable
        summary_msg = {
            "role": "system",
            "content": f"[对话历史摘要]\n{summary}",
        }
        compressed = system_messages + [summary_msg] + recent_messages

        new_tokens = sum(self.token_counter(m) for m in compressed)
        logger.info(f"Auto-compact complete: {total_tokens} → {new_tokens} tokens")

        return compressed

    def _split_messages(
        self, messages: List[Dict[str, Any]]
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """将消息分为旧消息and最近消息

        保持 tool_call/tool_result 配对完整性。
        """
        if len(messages) <= self.keep_recent_turns * 2:
            return [], messages

        # from后向前find分割点
        split_idx = len(messages)
        turn_count = 0

        for i in range(len(messages) - 1, -1, -1):
            role = messages[i].get("role", "")
            if role == "assistant":
                turn_count += 1
                if turn_count >= self.keep_recent_turns:
                    split_idx = i
                    break

        # 向前调整，确保not截断 tool_call/tool_result 配对
        while split_idx > 0:
            msg = messages[split_idx]
            role = msg.get("role", "")
            # tool_result not能脱离对应's assistant tool_call
            if role == "tool":
                split_idx -= 1
            else:
                break

        old = messages[:split_idx]
        recent = messages[split_idx:]
        return recent, old

    async def _summarize(self, messages: List[Dict[str, Any]]) -> Optional[str]:
        """用 LLM generate旧消息摘要"""
        if not self.provider:
            # 无 LLM provider 时使用简单拼接截断
            return self._simple_summarize(messages)

        try:
            # 构建摘要request
            text_parts = []
            for msg in messages:
                role = msg.get("role", "")
                content = msg.get("content", "")
                if role and content:
                    text_parts.append(f"[{role}] {content[:500]}")
                # toolcallinfo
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
                        "content": "你is一个对话摘要助手。请将以下对话历史compress为简洁's摘要，保留关keyinfoand决策。",
                    },
                    {
                        "role": "user",
                        "content": f"请将以下对话历史compress为200字以内's摘要：\n\n{combined}",
                    },
                ],
                temperature=0.3,
                max_tokens=300,
            )
            return response.content

        except Exception as e:
            logger.error(f"摘要generatefailed: {e}", exc_info=True)
            return None

    def _simple_summarize(self, messages: List[Dict[str, Any]]) -> str:
        """简单摘要（无 LLM 时's降级方案）"""
        parts = []
        for msg in messages:
            role = msg.get("role", "")
            content = msg.get("content", "")
            if role in ("user", "assistant") and content:
                parts.append(f"{role}: {content[:100]}...")
        return "之前's对话涉及：\n" + "\n".join(parts[:5])

    @staticmethod
    def _default_token_counter(message: Dict[str, Any]) -> int:
        """默认 token 计数（字符数 / 4 估算）"""
        content = message.get("content", "")
        if isinstance(content, str):
            return len(content) // 4
        return 0
