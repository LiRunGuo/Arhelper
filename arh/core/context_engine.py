"""
ContextEngine — 上下文管理与压缩

参考 OpenClaw context-engine、Claude Code message compaction，
取代旧的 arh.core.compact 简易版。

功能：
- count_tokens: 估算 messages token 数（用 tiktoken）
- should_compact: 判断是否需要压缩
- compact: 用 LLM 总结旧 messages，保留最近 N 轮 + system prompt
- 发出 Compaction StreamEvent 让用户看到压缩动作
"""

from typing import Any, Callable, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


def _count_tokens_simple(messages: List[Dict[str, Any]]) -> int:
    """简单估算：用 tiktoken 优先，回退到字符数 / 3"""
    try:
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        total = 0
        for m in messages:
            content = m.get("content") or ""
            if isinstance(content, list):
                # multimodal: text 子项
                content = " ".join(
                    c.get("text", "") for c in content if isinstance(c, dict)
                )
            total += len(enc.encode(str(content))) + 4  # +4 for role overhead
            # tool_calls 估算
            if "tool_calls" in m:
                for tc in m.get("tool_calls", []):
                    args = tc.get("function", {}).get("arguments", "")
                    total += len(enc.encode(str(args))) + 8
        return total
    except ImportError:
        # tiktoken 不可用，回退
        text = ""
        for m in messages:
            text += str(m.get("content") or "")
            if "tool_calls" in m:
                for tc in m.get("tool_calls", []):
                    text += str(tc.get("function", {}).get("arguments", ""))
        return max(1, len(text) // 3)


class ContextEngine:
    """上下文管理引擎"""

    def __init__(
        self,
        provider: Any = None,
        max_tokens: int = 100_000,
        keep_recent_turns: int = 4,
        compress_ratio_target: float = 0.3,
        # ↓ Hermes 风格的相对阈值：当 ctx_used / model_context_window >= threshold 触发
        # 默认 0.5（参考 hermes config compression.threshold: 0.5）
        threshold_ratio: float = 0.5,
        model_context_window: int = 0,
        protect_last_n: int = 20,
    ):
        """
        Args:
            provider: LLM provider，用于做摘要 / 也用于读 model context window
            max_tokens: 触发压缩的 token 阈值（绝对数；当 model_context_window 为 0 时使用）
            keep_recent_turns: 保留最近多少"轮"消息（assistant + user 算一轮）
            compress_ratio_target: 期望的压缩比（0.3 表示压缩到原大小的 30%）
            threshold_ratio: 相对阈值（占 model_context_window 的比例）。
                优先于 max_tokens：当 model_context_window > 0 时启用。
            model_context_window: 模型最大上下文长度。0 表示不知道，回退用 max_tokens。
            protect_last_n: 至少保留最近 N 条消息（不被压缩进摘要）
        """
        self.provider = provider
        self.max_tokens = max_tokens
        self.keep_recent_turns = keep_recent_turns
        self.compress_ratio_target = compress_ratio_target
        self.threshold_ratio = threshold_ratio
        self.model_context_window = model_context_window
        self.protect_last_n = protect_last_n

    def _effective_threshold(self) -> int:
        """实际触发阈值：若知道 model_context_window，按比例算；否则用 max_tokens"""
        if self.model_context_window > 0:
            return int(self.model_context_window * self.threshold_ratio)
        return self.max_tokens

    def count_tokens(self, messages: List[Dict[str, Any]]) -> int:
        return _count_tokens_simple(messages)

    def should_compact(self, messages: List[Dict[str, Any]]) -> bool:
        return self.count_tokens(messages) > self._effective_threshold()

    async def compact(
        self,
        messages: List[Dict[str, Any]],
        on_compact_event: Optional[Callable] = None,
    ) -> List[Dict[str, Any]]:
        """压缩消息列表

        策略：
        1. 始终保留 system message
        2. 始终保留最近 keep_recent_turns * 2 条
        3. 把中间的旧消息合并发给 LLM 总结
        4. 用一条 system 消息（"## 上下文摘要"）替代

        on_compact_event: 回调签名 (tokens_before, tokens_after, kept) -> None
        用于发 StreamEvent
        """
        if not self.should_compact(messages):
            return messages

        tokens_before = self.count_tokens(messages)
        threshold = self._effective_threshold()
        logger.info(
            f"[Compact] tokens_before={tokens_before} > threshold={threshold} "
            f"(model_window={self.model_context_window or 'unknown'})，触发压缩"
        )

        # 分离 system / 旧 / 最近
        system_msgs = [m for m in messages if m.get("role") == "system"]
        non_system = [m for m in messages if m.get("role") != "system"]

        # 同时尊重 keep_recent_turns 和 protect_last_n —— 取两者大者
        keep_count = max(self.keep_recent_turns * 2, self.protect_last_n)
        if len(non_system) <= keep_count:
            # 没有旧消息可压缩
            logger.info(
                f"[Compact] 消息数 {len(non_system)} ≤ 保护阈值 {keep_count}，跳过"
            )
            return messages

        recent_msgs = non_system[-keep_count:]
        old_msgs = non_system[:-keep_count]

        # 用 LLM 总结 old_msgs
        summary_text = ""
        if self.provider is not None and old_msgs:
            try:
                summary_text = await self._llm_summarize(old_msgs)
            except Exception as e:
                logger.warning(f"[Compact] LLM 摘要失败: {e}, 用降级摘要")
                summary_text = self._fallback_summarize(old_msgs)
        else:
            summary_text = self._fallback_summarize(old_msgs)

        # 拼回
        new_messages = list(system_msgs)
        new_messages.append({
            "role": "system",
            "content": (
                "## 历史对话摘要（已压缩）\n"
                f"前 {len(old_msgs)} 条消息已压缩为以下摘要，请基于此继续对话：\n\n"
                f"{summary_text}"
            ),
        })
        new_messages.extend(recent_msgs)

        tokens_after = self.count_tokens(new_messages)
        logger.info(
            f"[Compact] {tokens_before} → {tokens_after} tokens "
            f"(压缩 {tokens_before - tokens_after} tokens, 保留最近 {keep_count} 条)"
        )

        if on_compact_event:
            try:
                await on_compact_event(tokens_before, tokens_after, len(recent_msgs))
            except Exception:
                pass

        return new_messages

    async def _llm_summarize(self, old_msgs: List[Dict[str, Any]]) -> str:
        """用 LLM 总结旧消息"""
        # 拼出可读文本
        text_parts = []
        for m in old_msgs:
            role = m.get("role", "?")
            content = m.get("content") or ""
            if isinstance(content, list):
                content = " ".join(
                    c.get("text", "") for c in content if isinstance(c, dict)
                )
            tc_part = ""
            if "tool_calls" in m:
                tc_names = ",".join(tc.get("function", {}).get("name", "") for tc in m.get("tool_calls", []))
                tc_part = f" [调用工具: {tc_names}]"
            text_parts.append(f"{role}{tc_part}: {str(content)[:300]}")

        joined = "\n".join(text_parts)[:8000]  # 限制摘要输入

        prompt = (
            "请把以下多轮对话压缩成简明摘要，保留关键事实、决策、产物路径、用户偏好。"
            "用项目符号列出，不超过 500 字：\n\n" + joined
        )
        resp = await self.provider.chat(messages=[{"role": "user", "content": prompt}])
        return resp.content or "(摘要为空)"

    def _fallback_summarize(self, old_msgs: List[Dict[str, Any]]) -> str:
        """降级摘要：直接列出每条 message 的角色 + 截断内容"""
        lines = []
        for m in old_msgs:
            role = m.get("role", "?")
            content = m.get("content") or ""
            if isinstance(content, list):
                content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
            content_str = str(content)[:120].replace("\n", " ")
            lines.append(f"- [{role}] {content_str}")
        return "\n".join(lines[-30:])  # 最多 30 行
