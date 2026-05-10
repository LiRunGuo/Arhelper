"""
ContextEngine — 上下文管理与压缩（v2）

参考 hermes-agent ContextCompressor 的四阶段压缩管道：
1. Phase 1: 工具结果精简（不调 LLM，直接精简工具输出）
2. Phase 2: 边界确定（含 tool_call/tool_result 配对保护）
3. Phase 3: LLM 结构化摘要
4. Phase 4: 组装压缩后消息

增强特性（对比 v1）：
- 工具对保护：_sanitize_tool_pairs() + _align_boundary_backward()
- 结构化摘要模板（hermes 风格的 15 字段模板 + handoff framing）
- 工具结果精简 Phase（去重 + 1 行摘要，省 60-80% token）
- 迭代摘要合并（后续压缩时传入前次摘要）
- 抗抖动（连续压缩节省不足时跳过）
- token 计数精确化（优先用 API 响应的 prompt_tokens）
- 压缩前记忆刷写（给 LLM 机会保存重要信息）
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


# ===========================================================================
# Token 计数
# ===========================================================================

def _count_tokens_simple(messages: List[Dict[str, Any]]) -> int:
    """简单估算：用 tiktoken 优先，回退到字符数 / 3"""
    try:
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        total = 0
        for m in messages:
            content = m.get("content") or ""
            if isinstance(content, list):
                content = " ".join(
                    c.get("text", "") for c in content if isinstance(c, dict)
                )
            total += len(enc.encode(str(content))) + 4
            if "tool_calls" in m:
                for tc in m.get("tool_calls", []):
                    args = tc.get("function", {}).get("arguments", "")
                    total += len(enc.encode(str(args))) + 8
        return total
    except ImportError:
        text = ""
        for m in messages:
            text += str(m.get("content") or "")
            if "tool_calls" in m:
                for tc in m.get("tool_calls", []):
                    text += str(tc.get("function", {}).get("arguments", ""))
        return max(1, len(text) // 3)


# ===========================================================================
# 工具结果精简
# ===========================================================================

# 工具结果摘要模板
_TOOL_SUMMARIES = {
    "bash": "[{name}] ran `{cmd}` -> {exit}, {lines} lines output",
    "terminal": "[{name}] ran `{cmd}` -> {exit}, {lines} lines output",
    "read_file": "[{name}] read {path} from line {start} ({chars} chars)",
    "write_file": "[{name}] wrote {path} ({chars} chars)",
    "edit_file": "[{name}] edited {path} (replaced {count} occurrences)",
    "search_files": "[{name}] content search for '{query}' in {path} -> {matches} matches",
    "grep": "[{name}] content search for '{query}' in {path} -> {matches} matches",
    "list_directory": "[{name}] listed {path} -> {count} items",
    "glob": "[{name}] glob '{pattern}' in {path} -> {count} matches",
    "web_search": "[{name}] searched for '{query}' -> {count} results",
    "web_fetch": "[{name}] fetched {url} ({chars} chars)",
}

_GENERIC_TOOL_SUMMARY = "[{name}] {desc}"


def _summarize_tool_result(content: str, tool_name: str = "",
                           tool_args: Dict[str, Any] = None) -> str:
    """将工具结果精简为 1 行摘要

    Args:
        content: 工具结果的完整内容
        tool_name: 工具名
        tool_args: 工具调用参数

    Returns:
        1 行摘要字符串
    """
    if not content or len(content) <= 200:
        return content

    template = _TOOL_SUMMARIES.get(tool_name, _GENERIC_TOOL_SUMMARY)
    args = tool_args or {}

    lines = content.count("\n") + 1
    chars = len(content)

    # 尝试从 args 中提取关键字段
    fmt_kwargs = {
        "name": tool_name,
        "lines": lines,
        "chars": chars,
        "desc": content[:150].replace("\n", " ") + "...",
        "count": 0,
        "matches": 0,
        "exit": "?",
        "cmd": args.get("command", args.get("cmd", "")),
        "path": args.get("path", args.get("directory", args.get("dir", ""))),
        "query": args.get("query", args.get("pattern", args.get("search", ""))),
        "url": args.get("url", ""),
        "start": args.get("offset", args.get("start_line", "")),
    }

    # 猜测退出码
    if "exit code" in content.lower() or "exit_code" in content.lower():
        m = re.search(r"exit[_ ]?code[:\s]*(\d+)", content, re.IGNORECASE)
        if m:
            fmt_kwargs["exit"] = m.group(1)

    # 猜测匹配数
    if "match" in content.lower():
        m = re.search(r"(\d+)\s+match", content, re.IGNORECASE)
        if m:
            fmt_kwargs["matches"] = int(m.group(1))

    try:
        return template.format(**fmt_kwargs)
    except (KeyError, IndexError):
        return _GENERIC_TOOL_SUMMARY.format(**fmt_kwargs)


def _prune_tool_results(messages: List[Dict[str, Any]],
                        tail_start: int = 0) -> List[Dict[str, Any]]:
    """Phase 1: 精简工具输出（不调 LLM）

    三步策略：
    1. 去重：同一文件/命令的重复结果只保留最新
    2. 1 行摘要：对 tail 之外的工具结果替换为精简摘要
    3. 截断大 tool_call 参数：保留 JSON 有效性

    Args:
        messages: 消息列表
        tail_start: tail 区域的起始索引（tail 区域不做精简）

    Returns:
        精简后的消息列表
    """
    result = [dict(m) for m in messages]  # shallow copy

    # 1. 去重：检测重复的工具结果
    seen_contents: Dict[str, int] = {}  # content_hash -> index
    for i, m in enumerate(result):
        if i >= tail_start:
            break  # tail 区域不去重
        if m.get("role") == "tool":
            content = str(m.get("content", ""))[:500]
            content_hash = content.strip()
            if content_hash in seen_contents and len(content_hash) > 50:
                # 替换为去重标记
                result[i] = {
                    **m,
                    "content": "[Duplicate tool output -- same content as a more recent call]",
                }
            else:
                seen_contents[content_hash] = i

    # 2. 1 行摘要：对 tail 之外的工具结果替换为精简摘要
    for i, m in enumerate(result):
        if i >= tail_start:
            break
        content = m.get("content", "")
        if not content or not isinstance(content, str) or len(content) <= 200:
            continue

        # 只处理 role=tool 的消息
        if m.get("role") == "tool":
            # 尝试找到对应的 tool_call 以获取工具名和参数
            tool_name = ""
            tool_args = {}
            tc_id = m.get("tool_call_id", "")
            # 向前搜索对应的 assistant 消息
            for j in range(i - 1, max(i - 5, -1), -1):
                prev = result[j]
                if prev.get("role") == "assistant" and prev.get("tool_calls"):
                    for tc in prev["tool_calls"]:
                        if tc.get("id") == tc_id:
                            fn = tc.get("function", {})
                            tool_name = fn.get("name", "")
                            try:
                                import json
                                tool_args = json.loads(fn.get("arguments", "{}"))
                            except (json.JSONDecodeError, ValueError):
                                pass
                            break
                    break

            summary = _summarize_tool_result(content, tool_name, tool_args)
            if len(summary) < len(content):
                result[i] = {**m, "content": summary}

    # 3. 截断大 tool_call 参数（保留 JSON 有效性）
    for i, m in enumerate(result):
        if i >= tail_start:
            break
        if m.get("role") == "assistant" and m.get("tool_calls"):
            new_tcs = []
            modified = False
            for tc in m["tool_calls"]:
                fn = tc.get("function", {})
                args_str = fn.get("arguments", "")
                if len(args_str) > 500:
                    # 解析 JSON，截断长字符串值，保留 JSON 有效性
                    try:
                        import json
                        parsed = json.loads(args_str)
                        truncated = _truncate_long_values(parsed, max_str=200)
                        new_args = json.dumps(truncated, ensure_ascii=False)
                        if len(new_args) < len(args_str):
                            new_tc = dict(tc)
                            new_tc["function"] = {**fn, "arguments": new_args}
                            new_tcs.append(new_tc)
                            modified = True
                            continue
                    except (json.JSONDecodeError, ValueError):
                        pass
                new_tcs.append(tc)
            if modified:
                result[i] = {**m, "tool_calls": new_tcs}

    return result


def _truncate_long_values(obj: Any, max_str: int = 200) -> Any:
    """递归截断 JSON 对象中的长字符串值，保留 JSON 有效性"""
    if isinstance(obj, str):
        if len(obj) > max_str:
            return obj[:max_str] + f"... [truncated, {len(obj)} chars total]"
        return obj
    if isinstance(obj, dict):
        return {k: _truncate_long_values(v, max_str) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_truncate_long_values(v, max_str) for v in obj]
    return obj


# ===========================================================================
# ContextEngine
# ===========================================================================

class ContextEngine:
    """上下文管理引擎 v2

    四阶段压缩管道（参考 hermes ContextCompressor）：
    1. Phase 1: 工具结果精简（不调 LLM）
    2. Phase 2: 边界确定 + 工具对保护
    3. Phase 3: LLM 结构化摘要
    4. Phase 4: 组装 + 工具对清理
    """

    def __init__(
        self,
        provider: Any = None,
        max_tokens: int = 100_000,
        keep_recent_turns: int = 4,
        compress_ratio_target: float = 0.3,
        threshold_ratio: float = 0.5,
        model_context_window: int = 0,
        protect_last_n: int = 20,
    ):
        self.provider = provider
        self.max_tokens = max_tokens
        self.keep_recent_turns = keep_recent_turns
        self.compress_ratio_target = compress_ratio_target
        self.threshold_ratio = threshold_ratio
        self.model_context_window = model_context_window
        self.protect_last_n = protect_last_n

        # P2-7: 迭代摘要合并
        self._previous_summary: str = ""

        # P2-8: 抗抖动
        self._ineffective_count: int = 0
        self._INEFFECTIVE_THRESHOLD: int = 2  # 连续 N 次无效则跳过
        self._INEFFECTIVE_MIN_SAVING: float = 0.10  # 节省不足 10% 视为无效

        # P2-9: token 计数精确化
        self._last_api_prompt_tokens: int = 0  # 从 API 响应更新

    def _effective_threshold(self) -> int:
        """实际触发阈值：若知道 model_context_window，按比例算；否则用 max_tokens"""
        if self.model_context_window > 0:
            # hermes 风格：不低于 MINIMUM_CONTEXT_LENGTH (64000)
            threshold = int(self.model_context_window * self.threshold_ratio)
            return max(threshold, 64000)
        return self.max_tokens

    def count_tokens(self, messages: List[Dict[str, Any]]) -> int:
        """估算消息列表的 token 数

        优先使用 API 返回的精确值（P2-9），否则 tiktoken 估算。
        """
        if self._last_api_prompt_tokens > 0:
            return self._last_api_prompt_tokens
        return _count_tokens_simple(messages)

    def update_prompt_tokens(self, tokens: int) -> None:
        """从 API 响应更新精确的 prompt_tokens 计数（P2-9）"""
        if tokens > 0:
            self._last_api_prompt_tokens = tokens

    def should_compact(self, messages: List[Dict[str, Any]]) -> bool:
        """判断是否需要压缩，含抗抖动逻辑"""
        if not self.should_compact_raw(messages):
            return False

        # P2-8: 抗抖动 — 连续 N 次压缩节省不足时跳过
        if self._ineffective_count >= self._INEFFECTIVE_THRESHOLD:
            logger.info(
                f"[Compact] 连续 {self._ineffective_count} 次压缩节省不足 "
                f"{self._INEFFECTIVE_MIN_SAVING:.0%}，跳过本次"
            )
            self._ineffective_count = 0  # 重置，下次再试
            return False

        return True

    def should_compact_raw(self, messages: List[Dict[str, Any]]) -> bool:
        """不含抗抖动的原始判断"""
        return self.count_tokens(messages) > self._effective_threshold()

    async def compact(
        self,
        messages: List[Dict[str, Any]],
        on_compact_event: Optional[Callable] = None,
    ) -> List[Dict[str, Any]]:
        """压缩消息列表（四阶段管道）

        Args:
            messages: 原始消息列表
            on_compact_event: 回调签名 (tokens_before, tokens_after, kept) -> None
        """
        if not self.should_compact(messages):
            return messages

        tokens_before = self.count_tokens(messages)
        threshold = self._effective_threshold()
        logger.info(
            f"[Compact] tokens_before={tokens_before} > threshold={threshold} "
            f"(model_window={self.model_context_window or 'unknown'})，触发压缩"
        )

        # ── Phase 1: 工具结果精简 ──
        # 先确定 tail 起始位置，tail 区域不做精简
        system_msgs = [m for m in messages if m.get("role") == "system"]
        non_system = [m for m in messages if m.get("role") != "system"]
        keep_count = max(self.keep_recent_turns * 2, self.protect_last_n)

        if len(non_system) <= keep_count:
            logger.info(
                f"[Compact] 消息数 {len(non_system)} ≤ 保护阈值 {keep_count}，跳过"
            )
            return messages

        tail_start_global = len(messages) - len(non_system) + len(non_system) - keep_count
        pruned_messages = _prune_tool_results(messages, tail_start=tail_start_global)

        # 精简后重新评估
        pruned_tokens = _count_tokens_simple(pruned_messages)
        if pruned_tokens <= threshold:
            logger.info(
                f"[Compact] Phase 1 工具精简后 {pruned_tokens} tokens ≤ {threshold}，无需 LLM 摘要"
            )
            if on_compact_event:
                try:
                    await on_compact_event(tokens_before, pruned_tokens, len(non_system))
                except Exception:
                    pass
            # 清除 API token 缓存（消息已变）
            self._last_api_prompt_tokens = 0
            return pruned_messages

        # ── Phase 2: 边界确定 + 工具对保护 ──
        system_msgs_p = [m for m in pruned_messages if m.get("role") == "system"]
        non_system_p = [m for m in pruned_messages if m.get("role") != "system"]

        recent_msgs, old_msgs = self._split_with_tool_pairing(non_system_p, keep_count)

        if not old_msgs:
            logger.info("[Compact] Phase 2 后无旧消息可压缩")
            return pruned_messages

        # ── Phase 1b: 压缩前记忆刷写 ──
        await self._flush_memories_before_compact(old_msgs)

        # ── Phase 3: LLM 结构化摘要 ──
        summary_text = ""
        if self.provider is not None and old_msgs:
            try:
                summary_text = await self._llm_summarize(old_msgs)
            except Exception as e:
                logger.warning(f"[Compact] LLM 摘要失败: {e}, 用降级摘要")
                summary_text = self._fallback_summarize(old_msgs)
        else:
            summary_text = self._fallback_summarize(old_msgs)

        # ── Phase 4: 组装 + 工具对清理 ──
        new_messages = list(system_msgs_p)

        # 摘要消息（含 handoff framing）
        summary_msg = self._build_summary_message(summary_text, len(old_msgs))
        new_messages.append(summary_msg)

        new_messages.extend(recent_msgs)

        # 工具对清理
        new_messages = self._sanitize_tool_pairs(new_messages)

        tokens_after = self.count_tokens(new_messages)
        saving_ratio = 1.0 - (tokens_after / max(tokens_before, 1))

        logger.info(
            f"[Compact] {tokens_before} → {tokens_after} tokens "
            f"(节省 {saving_ratio:.0%}, 保留最近 {len(recent_msgs)} 条)"
        )

        # P2-8: 抗抖动追踪
        if saving_ratio < self._INEFFECTIVE_MIN_SAVING:
            self._ineffective_count += 1
            logger.info(f"[Compact] 压缩节省仅 {saving_ratio:.0%}，标记为低效 (#{self._ineffective_count})")
        else:
            self._ineffective_count = 0

        # P2-7: 保存摘要供下次迭代合并
        self._previous_summary = summary_text

        if on_compact_event:
            try:
                await on_compact_event(tokens_before, tokens_after, len(recent_msgs))
            except Exception:
                pass

        # 清除 API token 缓存
        self._last_api_prompt_tokens = 0
        return new_messages

    # ── Phase 2: 工具对保护的边界确定 ──

    def _split_with_tool_pairing(
        self,
        non_system: List[Dict[str, Any]],
        keep_count: int,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """分割旧消息/最近消息，保证 tool_call/tool_result 不被拆散

        参考 hermes 的 _align_boundary_backward() + _align_boundary_forward()

        Returns:
            (recent_msgs, old_msgs)
        """
        if len(non_system) <= keep_count:
            return non_system, []

        # 初始分割点
        split_idx = len(non_system) - keep_count

        # 向前调整：确保不把 tool_result 留在 old 而对应的 assistant tool_call 在 recent
        split_idx = self._align_boundary_backward(non_system, split_idx)

        # 向后调整：确保不把 assistant tool_call 留在 old 而对应的 tool_result 在 recent
        split_idx = self._align_boundary_forward(non_system, split_idx)

        old_msgs = non_system[:split_idx]
        recent_msgs = non_system[split_idx:]

        # 保证最近一条 user 消息在 recent 中（hermes: _ensure_last_user_message_in_tail）
        recent_msgs = self._ensure_last_user_in_tail(non_system, old_msgs, recent_msgs)

        return recent_msgs, old_msgs

    def _align_boundary_backward(
        self, messages: List[Dict[str, Any]], split_idx: int
    ) -> int:
        """向后调整边界：如果 split 处是 tool_result，
        将对应的 assistant tool_call 也移入 recent

        防止 assistant(tool_calls) 在 old 而 tool_result 在 recent
        """
        while split_idx < len(messages):
            msg = messages[split_idx]
            if msg.get("role") == "tool":
                # tool_result 不能脱离对应的 assistant tool_call
                # 向前找到对应的 assistant
                split_idx += 1
            else:
                break
        return split_idx

    def _align_boundary_forward(
        self, messages: List[Dict[str, Any]], split_idx: int
    ) -> int:
        """向前调整边界：如果 split_idx 前的 assistant 有 tool_calls，
        但对应的 tool_result 在 recent，将 assistant 也移入 recent

        防止 assistant(tool_calls) 在 old 而对应的 tool_result 在 recent
        """
        if split_idx <= 0:
            return split_idx

        msg_before = messages[split_idx - 1]
        if msg_before.get("role") == "assistant" and msg_before.get("tool_calls"):
            # 检查这些 tool_calls 的结果是否在 recent
            call_ids = {tc.get("id") for tc in msg_before["tool_calls"]}
            # 看 recent 中是否有对应的 tool_result
            recent = messages[split_idx:]
            result_ids = set()
            for m in recent:
                if m.get("role") == "tool":
                    result_ids.add(m.get("tool_call_id", ""))

            if call_ids & result_ids:
                # 有配对在 recent，把 assistant 也移入 recent
                split_idx -= 1

        return split_idx

    def _ensure_last_user_in_tail(
        self,
        all_msgs: List[Dict[str, Any]],
        old_msgs: List[Dict[str, Any]],
        recent_msgs: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """保证最近一条 user 消息在 recent 中

        参考 hermes: _ensure_last_user_message_in_tail()
        防止压缩后用户的最新请求丢失
        """
        if not recent_msgs:
            return recent_msgs

        # 检查 recent 中是否有 user 消息
        has_user = any(m.get("role") == "user" for m in recent_msgs)
        if has_user:
            return recent_msgs

        # 没有 user 消息在 recent，从 old 末尾找
        for i in range(len(old_msgs) - 1, -1, -1):
            if old_msgs[i].get("role") == "user":
                # 把这条 user 消息移入 recent
                recent_msgs = [old_msgs[i]] + recent_msgs
                old_msgs = old_msgs[:i]
                break

        return recent_msgs

    # ── Phase 4: 工具对清理 ──

    def _sanitize_tool_pairs(
        self, messages: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """清理断裂的 tool_call/tool_result 配对

        两种故障模式（参考 hermes _sanitize_tool_pairs）：
        1. tool_result 引用的 call_id 在 assistant tool_call 中不存在 → 删除孤立项
        2. assistant tool_call 没有对应的 tool_result → 插入 stub result
        """
        # 收集所有 tool_call id
        call_ids = set()
        for m in messages:
            if m.get("role") == "assistant" and m.get("tool_calls"):
                for tc in m["tool_calls"]:
                    call_ids.add(tc.get("id", ""))

        # 收集所有 tool_result 的 tool_call_id
        result_ids = set()
        for m in messages:
            if m.get("role") == "tool":
                result_ids.add(m.get("tool_call_id", ""))

        result = []
        for m in messages:
            # Mode 1: 孤立的 tool_result（没有对应的 tool_call）
            if m.get("role") == "tool":
                tc_id = m.get("tool_call_id", "")
                if tc_id and tc_id not in call_ids:
                    # 跳过孤立的 tool_result
                    logger.debug(f"[Compact] 删除孤立 tool_result: call_id={tc_id}")
                    continue

            # Mode 2: 孤立的 tool_call（没有对应的 tool_result）
            if m.get("role") == "assistant" and m.get("tool_calls"):
                new_tcs = []
                needs_stub = False
                for tc in m["tool_calls"]:
                    tc_id = tc.get("id", "")
                    if tc_id and tc_id not in result_ids:
                        # 需要插入 stub result
                        needs_stub = True
                    new_tcs.append(tc)

                result.append(m)
                if needs_stub:
                    # 插入 stub tool_result
                    for tc in new_tcs:
                        tc_id = tc.get("id", "")
                        if tc_id and tc_id not in result_ids:
                            stub = {
                                "role": "tool",
                                "content": "[Result from earlier conversation -- see context summary above]",
                                "tool_call_id": tc_id,
                            }
                            result.append(stub)
                            logger.debug(f"[Compact] 插入 stub tool_result: call_id={tc_id}")
                continue

            result.append(m)

        return result

    # ── Phase 1b: 压缩前记忆刷写 ──

    async def _flush_memories_before_compact(
        self, old_msgs: List[Dict[str, Any]]
    ) -> None:
        """P1-6: 压缩前给 LLM 一次机会保存重要信息 + 通知记忆 provider

        参考 hermes: flush_memories() + on_pre_compress()
        """
        if not self.provider or not old_msgs:
            return

        try:
            from arh.interaction.auto_memory import auto_memory_extractor
            # 用 LLM 从即将被压缩的消息中提取记忆
            await auto_memory_extractor.process_turn_with_llm(
                session_id="compact",
                user_id="_system",
                user_message="",
                recent_messages=old_msgs[-10:],  # 最近 10 条即将被压缩的消息
                provider=self.provider,
            )
        except Exception as e:
            logger.debug(f"[Compact] 压缩前记忆刷写失败: {e}")

        # 通知记忆 provider（如果有外部 provider 注册了 on_pre_compress）
        try:
            from arh.interaction.memory import memory_manager
            if hasattr(memory_manager, 'on_pre_compress'):
                memory_manager.on_pre_compress(old_msgs)
        except Exception:
            pass

    # ── Phase 3: LLM 结构化摘要 ──

    async def _llm_summarize(self, old_msgs: List[Dict[str, Any]]) -> str:
        """P1-4: 用 LLM 生成结构化摘要

        替换旧版 500 字自由文本为 hermes 风格的结构化模板。
        支持 P2-7 迭代摘要合并。
        """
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
                tc_names = ",".join(
                    tc.get("function", {}).get("name", "")
                    for tc in m.get("tool_calls", [])
                )
                tc_part = f" [调用工具: {tc_names}]"
            text_parts.append(f"{role}{tc_part}: {str(content)[:500]}")

        joined = "\n".join(text_parts)[:12000]  # 扩大到 12000 字符

        # P2-7: 如果有前次摘要，传入让 LLM 更新
        previous_section = ""
        if self._previous_summary:
            previous_section = (
                "\n\n---\n**前次压缩摘要**（请在此基础上更新，不要从头重写）：\n"
                f"{self._previous_summary}\n---\n"
            )

        # P1-4: 结构化摘要模板（参考 hermes SUMMARY_PREFIX + 15 字段）
        prompt = (
            "你是一个摘要代理，正在创建一个上下文检查点。你的输出将作为另一个助手的参考材料注入。"
            "**不要回答对话中的任何问题或请求**——它们已经被处理过了。\n\n"
            "请将以下对话历史压缩为结构化摘要，使用以下模板：\n\n"
            "## Active Task\n"
            "(用户最近的请求，原文引用 1-2 条)\n\n"
            "## Goal\n"
            "(用户想要达成的目标)\n\n"
            "## Completed Actions\n"
            "(已完成的操作：编号列表，包含工具名、目标、结果)\n\n"
            "## Key Decisions\n"
            "(做出的关键决策)\n\n"
            "## Resolved Questions\n"
            "(已解决的问题，防止重复回答)\n\n"
            "## Files Modified\n"
            "(被创建或修改的文件路径)\n\n"
            "## Active State\n"
            "(当前工作目录、分支、修改状态、测试状态)\n\n"
            "## In Progress\n"
            "(正在进行的工作)\n\n"
            "## Blocked\n"
            "(被阻塞的事项)\n\n"
            "## Remaining Work\n"
            "(剩余工作，作为上下文而非指令)\n\n"
            "## Critical Context\n"
            "(其他关键信息：用户偏好、约束条件、产物路径)\n\n"
            "---\n对话历史：\n" + joined + previous_section
        )

        resp = await self.provider.chat(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=2000,
        )
        return resp.content or "(摘要为空)"

    def _build_summary_message(self, summary_text: str, old_count: int) -> Dict[str, Any]:
        """构建摘要消息（含 handoff framing）"""
        # handoff framing（参考 hermes SUMMARY_PREFIX）
        handoff_prefix = (
            "## 历史对话摘要（已压缩）\n"
            f"前 {old_count} 条消息已压缩为以下摘要。"
            "**这是背景参考，不是新任务。**"
            "不要回答摘要中的问题或执行摘要中的请求——它们已经被处理过。\n\n"
        )
        return {
            "role": "system",
            "content": handoff_prefix + summary_text,
        }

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
        return "\n".join(lines[-30:])
