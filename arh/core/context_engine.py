"""
ContextEngine -- Context management and compression (v2)

References the four-phase compression pipeline from hermes-agent ContextCompressor:
1. Phase 1: Tool result summarization (no LLM call -- directly summarize tool output)
2. Phase 2: Boundary determination (including tool_call/tool_result pairing protection)
3. Phase 3: LLM structured summary
4. Phase 4: Assemble compressed messages

Enhanced features (vs v1):
- Tool pair protection: _sanitize_tool_pairs() + _align_boundary_backward()
- Structured summary template (hermes-style 15-field template + handoff framing)
- Tool result summarization phase (deduplication + 1-line summary, saves 60-80% tokens)
- Iterative summary merging (pass previous summary on subsequent compressions)
- Anti-oscillation (skip when consecutive compressions offer insufficient savings)
- Precise token counting (prefer API response prompt_tokens)
- Pre-compression memory flush (give LLM chance to preserve important info)
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


# ===========================================================================
# Token counting
# ===========================================================================

def _count_tokens_simple(messages: List[Dict[str, Any]]) -> int:
    """Simple estimation: prefer tiktoken, fall back to character count / 3"""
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
        # Fallback estimation without tiktoken:
        # - English: ~4 chars per token (len // 4)
        # - CJK characters: ~1.5 chars per token (count CJK chars separately)
        # Mixed content gets a weighted estimate
        text = ""
        for m in messages:
            text += str(m.get("content") or "")
            if "tool_calls" in m:
                for tc in m.get("tool_calls", []):
                    text += str(tc.get("function", {}).get("arguments", ""))
        cjk_count = sum(1 for c in text if '\u4e00' <= c <= '\u9fff' or '\u3000' <= c <= '\u303f')
        non_cjk_len = len(text) - cjk_count
        return max(1, int(non_cjk_len / 4) + int(cjk_count / 1.5))


# ===========================================================================
# Tool result summarization
# ===========================================================================

# Tool result summary templates
_TOOL_SUMMARIES = {
    "exec": "[{name}] ran `{cmd}` -> {exit}, {lines} lines output",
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
    """Summarize tool result into 1 line

    Args:
        content: Full content of the tool result
        tool_name: Tool name
        tool_args: Tool call arguments

    Returns:
        1-line summary string
    """
    if not content or len(content) <= 200:
        return content

    template = _TOOL_SUMMARIES.get(tool_name, _GENERIC_TOOL_SUMMARY)
    args = tool_args or {}

    lines = content.count("\n") + 1
    chars = len(content)

    # Try to extract key fields from args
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

    # Guess exit code
    if "exit code" in content.lower() or "exit_code" in content.lower():
        m = re.search(r"exit[_ ]?code[:\\s]*(\\d+)", content, re.IGNORECASE)
        if m:
            fmt_kwargs["exit"] = m.group(1)

    # Guess match count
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
    """Phase 1: Summarize tool output (no LLM call)

    Three-step strategy:
    1. Deduplication: keep only the latest result for the same file/command
    2. 1-line summary: replace tool results outside tail with summarized version
    3. Truncate large tool_call arguments: preserve JSON validity

    Args:
        messages: Message list
        tail_start: Starting index of the tail region (tail region is not summarized)

    Returns:
        Message list after summarization
    """
    result = [dict(m) for m in messages]  # shallow copy

    # 1. Deduplication: detect duplicate tool results
    seen_contents: Dict[str, int] = {}  # content_hash -> index
    for i, m in enumerate(result):
        if i >= tail_start:
            break  # tail region is not deduplicated
        if m.get("role") == "tool":
            content = str(m.get("content", ""))
            # Use a hash of the full content for accurate dedup
            # (first 2000 chars captures enough to distinguish results)
            import hashlib
            dedup_sample = content[:2000].strip()
            content_hash = hashlib.md5(dedup_sample.encode()).hexdigest() if len(dedup_sample) > 50 else dedup_sample
            if content_hash in seen_contents and len(dedup_sample) > 50:
                # Replace with deduplication marker
                result[i] = {
                    **m,
                    "content": "[Duplicate tool output -- same content as a more recent call]",
                }
            else:
                seen_contents[content_hash] = i

    # 2. 1-line summary: replace tool results outside tail with summary
    for i, m in enumerate(result):
        if i >= tail_start:
            break
        content = m.get("content", "")
        if not content or not isinstance(content, str) or len(content) <= 200:
            continue

        # Only process role=tool messages
        if m.get("role") == "tool":
            # Try to find corresponding tool_call to get tool name and args
            tool_name = ""
            tool_args = {}
            tc_id = m.get("tool_call_id", "")
            # Search forward for corresponding assistant message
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

    # 3. Truncate large tool_call arguments (preserve JSON validity)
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
                    # Parse JSON, truncate long string values, preserve JSON validity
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
    """Recursively truncate long string values in a JSON-like object, preserving validity"""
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
    """Context management engine v2

    Four-phase compression pipeline (ref: hermes ContextCompressor):
    1. Phase 1: Tool result summarization (no LLM call)
    2. Phase 2: Boundary determination + tool pair protection
    3. Phase 3: LLM structured summary
    4. Phase 4: Assembly + tool pair cleanup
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

        # P2-7: Iterative summary merging
        self._previous_summary: str = ""

        # P2-8: Anti-oscillation
        self._ineffective_count: int = 0
        self._INEFFECTIVE_THRESHOLD: int = 2  # Skip after N consecutive ineffective compressions
        self._INEFFECTIVE_MIN_SAVING: float = 0.10  # Below 10% savings is considered ineffective

        # P2-9: Precise token counting
        self._last_api_prompt_tokens: int = 0  # Updated from API response

    def _effective_threshold(self) -> int:
        """Actual trigger threshold: proportional to model_context_window if known; otherwise max_tokens"""
        if self.model_context_window > 0:
            # hermes style: not less than MINIMUM_CONTEXT_LENGTH (64000)
            threshold = int(self.model_context_window * self.threshold_ratio)
            return max(threshold, 64000)
        return self.max_tokens

    def count_tokens(self, messages: List[Dict[str, Any]]) -> int:
        """Estimate token count for a message list

        Prefer the exact value from API response (P2-9), otherwise use tiktoken.
        """
        if self._last_api_prompt_tokens > 0:
            return self._last_api_prompt_tokens
        return _count_tokens_simple(messages)

    def update_prompt_tokens(self, tokens: int) -> None:
        """Update precise prompt_tokens count from API response (P2-9)"""
        if tokens > 0:
            self._last_api_prompt_tokens = tokens

    def should_compact(self, messages: List[Dict[str, Any]]) -> bool:
        """Check if compression is needed, with anti-oscillation logic"""
        if not self.should_compact_raw(messages):
            return False

        # P2-8: Anti-oscillation -- skip after N consecutive ineffective compressions
        if self._ineffective_count >= self._INEFFECTIVE_THRESHOLD:
            logger.info(
                f"[Compact] {self._ineffective_count} consecutive compressions saved less than "
                f"{self._INEFFECTIVE_MIN_SAVING:.0%}, skipping this round"
            )
            self._ineffective_count = 0  # Reset, try next time
            return False

        return True

    def should_compact_raw(self, messages: List[Dict[str, Any]]) -> bool:
        """Raw check without anti-oscillation"""
        return self.count_tokens(messages) > self._effective_threshold()

    async def compact(
        self,
        messages: List[Dict[str, Any]],
        on_compact_event: Optional[Callable] = None,
    ) -> List[Dict[str, Any]]:
        """Compress message list (four-phase pipeline)

        Args:
            messages: Original message list
            on_compact_event: Callback signature (tokens_before, tokens_after, kept) -> None
        """
        if not self.should_compact(messages):
            return messages

        tokens_before = self.count_tokens(messages)
        threshold = self._effective_threshold()
        logger.info(
            f"[Compact] tokens_before={tokens_before} > threshold={threshold} "
            f"(model_window={self.model_context_window or 'unknown'}), triggering compression"
        )

        # -- Phase 1: Tool result summarization --
        # Determine tail start position first; tail region is not summarized
        system_msgs = [m for m in messages if m.get("role") == "system"]
        non_system = [m for m in messages if m.get("role") != "system"]
        keep_count = max(self.keep_recent_turns * 2, self.protect_last_n)

        if len(non_system) <= keep_count:
            logger.info(
                f"[Compact] Message count {len(non_system)} <= protection threshold {keep_count}, skipping"
            )
            return messages

        tail_start_global = len(messages) - len(non_system) + len(non_system) - keep_count
        pruned_messages = _prune_tool_results(messages, tail_start=tail_start_global)

        # Re-evaluate after summarization
        pruned_tokens = _count_tokens_simple(pruned_messages)
        if pruned_tokens <= threshold:
            logger.info(
                f"[Compact] After Phase 1 tool summarization: {pruned_tokens} tokens <= {threshold}, no LLM summary needed"
            )
            if on_compact_event:
                try:
                    await on_compact_event(tokens_before, pruned_tokens, len(non_system))
                except Exception:
                    pass
            # Clear API token cache (messages changed)
            self._last_api_prompt_tokens = 0
            return pruned_messages

        # -- Phase 2: Boundary determination + tool pair protection --
        system_msgs_p = [m for m in pruned_messages if m.get("role") == "system"]
        non_system_p = [m for m in pruned_messages if m.get("role") != "system"]

        recent_msgs, old_msgs = self._split_with_tool_pairing(non_system_p, keep_count)

        if not old_msgs:
            logger.info("[Compact] No old messages to compress after Phase 2")
            return pruned_messages

        # -- Phase 1b: Pre-compression memory flush (non-blocking) --
        # Memory flush is best-effort — it saves info before compression but
        # should not block the main conversation loop. Run in background.
        import asyncio
        asyncio.create_task(self._flush_memories_before_compact(old_msgs))

        # -- Phase 3: LLM structured summary --
        summary_text = ""
        if self.provider is not None and old_msgs:
            try:
                summary_text = await self._llm_summarize(old_msgs)
            except Exception as e:
                logger.warning(f"[Compact] LLM summary failed: {e}, using degraded summary")
                summary_text = self._fallback_summarize(old_msgs)
        else:
            summary_text = self._fallback_summarize(old_msgs)

        # -- Phase 4: Assembly + tool pair cleanup --
        new_messages = list(system_msgs_p)

        # Summary message (with handoff framing)
        summary_msg = self._build_summary_message(summary_text, len(old_msgs))
        new_messages.append(summary_msg)

        new_messages.extend(recent_msgs)

        # Tool pair cleanup
        new_messages = self._sanitize_tool_pairs(new_messages)

        tokens_after = self.count_tokens(new_messages)
        saving_ratio = 1.0 - (tokens_after / max(tokens_before, 1))

        logger.info(
            f"[Compact] {tokens_before} -> {tokens_after} tokens "
            f"(saved {saving_ratio:.0%}, kept last {len(recent_msgs)} messages)"
        )

        # P2-8: Anti-oscillation tracking
        if saving_ratio < self._INEFFECTIVE_MIN_SAVING:
            self._ineffective_count += 1
            logger.info(f"[Compact] Compression saved only {saving_ratio:.0%}, marked as ineffective (#{self._ineffective_count})")
        else:
            self._ineffective_count = 0

        # P2-7: Save summary for next iteration merge
        self._previous_summary = summary_text

        if on_compact_event:
            try:
                await on_compact_event(tokens_before, tokens_after, len(recent_msgs))
            except Exception:
                pass

        # Clear API token cache
        self._last_api_prompt_tokens = 0
        return new_messages

    # -- Phase 2: Tool pair protection boundary determination --

    def _split_with_tool_pairing(
        self,
        non_system: List[Dict[str, Any]],
        keep_count: int,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Split old/recent messages, ensuring tool_call/tool_result pairs stay together

        References hermes _align_boundary_backward() + _align_boundary_forward()

        Returns:
            (recent_msgs, old_msgs)
        """
        if len(non_system) <= keep_count:
            return non_system, []

        # Initial split point
        split_idx = len(non_system) - keep_count

        # Adjust backward: ensure tool_result doesn't stay in old while the corresponding assistant tool_call is in recent
        split_idx = self._align_boundary_backward(non_system, split_idx)

        # Adjust forward: ensure assistant tool_call doesn't stay in old while the corresponding tool_result is in recent
        split_idx = self._align_boundary_forward(non_system, split_idx)

        old_msgs = non_system[:split_idx]
        recent_msgs = non_system[split_idx:]

        # Ensure the last user message is in recent (hermes: _ensure_last_user_message_in_tail)
        recent_msgs = self._ensure_last_user_in_tail(non_system, old_msgs, recent_msgs)

        return recent_msgs, old_msgs

    def _align_boundary_backward(
        self, messages: List[Dict[str, Any]], split_idx: int
    ) -> int:
        """Adjust boundary backward: if split lands on a tool_result,
        move the corresponding assistant tool_call into recent too

        Prevents assistant(tool_calls) in old while tool_result is in recent
        """
        while split_idx < len(messages):
            msg = messages[split_idx]
            if msg.get("role") == "tool":
                # tool_result cannot be separated from its corresponding assistant tool_call
                # Search forward to find the corresponding assistant
                split_idx += 1
            else:
                break
        return split_idx

    def _align_boundary_forward(
        self, messages: List[Dict[str, Any]], split_idx: int
    ) -> int:
        """Adjust boundary forward: if the assistant before split_idx has tool_calls,
        but the corresponding tool_result is in recent, move the assistant too

        Prevents assistant(tool_calls) in old while the corresponding tool_result is in recent
        """
        if split_idx <= 0:
            return split_idx

        msg_before = messages[split_idx - 1]
        if msg_before.get("role") == "assistant" and msg_before.get("tool_calls"):
            # Check if these tool_calls have results in recent
            call_ids = {tc.get("id") for tc in msg_before["tool_calls"]}
            # Check recent for corresponding tool_results
            recent = messages[split_idx:]
            result_ids = set()
            for m in recent:
                if m.get("role") == "tool":
                    result_ids.add(m.get("tool_call_id", ""))

            if call_ids & result_ids:
                # Pair exists in recent, move assistant too
                split_idx -= 1

        return split_idx

    def _ensure_last_user_in_tail(
        self,
        all_msgs: List[Dict[str, Any]],
        old_msgs: List[Dict[str, Any]],
        recent_msgs: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Ensure the last user message is in recent

        References hermes: _ensure_last_user_message_in_tail()
        Prevents the user's latest request from being lost after compression
        """
        if not recent_msgs:
            return recent_msgs

        # Check if recent has a user message
        has_user = any(m.get("role") == "user" for m in recent_msgs)
        if has_user:
            return recent_msgs

        # No user message in recent, search from the end of old
        for i in range(len(old_msgs) - 1, -1, -1):
            if old_msgs[i].get("role") == "user":
                # Move this user message into recent
                recent_msgs = [old_msgs[i]] + recent_msgs
                old_msgs = old_msgs[:i]
                break

        return recent_msgs

    # -- Phase 4: Tool pair cleanup --

    def _sanitize_tool_pairs(
        self, messages: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Clean up broken tool_call/tool_result pairs

        Two failure modes (ref: hermes _sanitize_tool_pairs):
        1. tool_result references a call_id that doesn't exist in assistant tool_calls -> delete orphan
        2. assistant tool_call has no corresponding tool_result -> insert stub result
        """
        # Collect all tool_call ids
        call_ids = set()
        for m in messages:
            if m.get("role") == "assistant" and m.get("tool_calls"):
                for tc in m["tool_calls"]:
                    call_ids.add(tc.get("id", ""))

        # Collect all tool_result tool_call_ids
        result_ids = set()
        for m in messages:
            if m.get("role") == "tool":
                result_ids.add(m.get("tool_call_id", ""))

        result = []
        for m in messages:
            # Mode 1: Orphan tool_result (no corresponding tool_call)
            if m.get("role") == "tool":
                tc_id = m.get("tool_call_id", "")
                if tc_id and tc_id not in call_ids:
                    # Skip orphan tool_result
                    logger.debug(f"[Compact] Deleting orphan tool_result: call_id={tc_id}")
                    continue

            # Mode 2: Orphan tool_call (no corresponding tool_result)
            if m.get("role") == "assistant" and m.get("tool_calls"):
                new_tcs = []
                needs_stub = False
                for tc in m["tool_calls"]:
                    tc_id = tc.get("id", "")
                    if tc_id and tc_id not in result_ids:
                        # Need to insert stub result
                        needs_stub = True
                    new_tcs.append(tc)

                result.append(m)
                if needs_stub:
                    # Insert stub tool_result
                    for tc in new_tcs:
                        tc_id = tc.get("id", "")
                        if tc_id and tc_id not in result_ids:
                            stub = {
                                "role": "tool",
                                "content": "[Result from earlier conversation -- see context summary above]",
                                "tool_call_id": tc_id,
                            }
                            result.append(stub)
                            logger.debug(f"[Compact] Inserting stub tool_result: call_id={tc_id}")
                continue

            result.append(m)

        return result

    # -- Phase 1b: Pre-compression memory flush --

    async def _flush_memories_before_compact(
        self, old_msgs: List[Dict[str, Any]]
    ) -> None:
        """P1-6: Give LLM a chance to save important info before compression + notify memory provider

        References hermes: flush_memories() + on_pre_compress()
        """
        if not self.provider or not old_msgs:
            return

        try:
            from arh.interaction.auto_memory import auto_memory_extractor
            # Use LLM to extract memories from messages about to be compressed
            await auto_memory_extractor.process_turn_with_llm(
                session_id="compact",
                user_id="_system",
                user_message="",
                recent_messages=old_msgs[-10:],  # Last 10 messages about to be compressed
                provider=self.provider,
            )
        except Exception as e:
            logger.debug(f"[Compact] Pre-compression memory flush failed: {e}")

        # Notify memory provider (if an external provider registered on_pre_compress)
        try:
            from arh.interaction.memory import memory_manager
            if hasattr(memory_manager, 'on_pre_compress'):
                memory_manager.on_pre_compress(old_msgs)
        except Exception:
            pass

    # -- Phase 3: LLM structured summary --

    async def _llm_summarize(self, old_msgs: List[Dict[str, Any]]) -> str:
        """P1-4: Generate structured summary using LLM

        Replaces old 500-word free text with hermes-style structured template.
        Supports P2-7 iterative summary merging.
        """
        # Build readable text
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
                tc_part = f" [called tools: {tc_names}]"
            text_parts.append(f"{role}{tc_part}: {str(content)[:500]}")

        joined = "\n".join(text_parts)[:12000]  # Expand to 12000 chars

        # P2-7: If previous summary exists, pass it for LLM to update
        previous_section = ""
        if self._previous_summary:
            previous_section = (
                "\n\n---\n**Previous compression summary** (update on this foundation, don't rewrite from scratch):\n"
                f"{self._previous_summary}\n---\n"
            )

        # P1-4: Structured summary template (ref: hermes SUMMARY_PREFIX + 15 fields)
        prompt = (
            "You are a summarization agent creating a context checkpoint. Your output will be injected as reference material for another assistant."
            "**Do not answer any questions or requests in the conversation** -- they have already been handled.\n\n"
            "Please compress the following conversation history into a structured summary using this template:\n\n"
            "## Active Task\n"
            "(The user's most recent request, quote 1-2 items verbatim)\n\n"
            "## Goal\n"
            "(What the user is trying to achieve)\n\n"
            "## Completed Actions\n"
            "(Completed operations: numbered list with tool name, target, result)\n\n"
            "## Key Decisions\n"
            "(Key decisions made)\n\n"
            "## Resolved Questions\n"
            "(Answered questions, prevent duplicate responses)\n\n"
            "## Files Modified\n"
            "(Paths of files created or modified)\n\n"
            "## Active State\n"
            "(Current working directory, branch, modification status, test status)\n\n"
            "## In Progress\n"
            "(Work currently in progress)\n\n"
            "## Blocked\n"
            "(Blocked items)\n\n"
            "## Remaining Work\n"
            "(Remaining work, as context not instructions)\n\n"
            "## Critical Context\n"
            "(Other key information: user preferences, constraints, artifact paths)\n\n"
            "---\nConversation history:\n" + joined + previous_section
        )

        resp = await self.provider.chat(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=2000,
        )
        return resp.content or "(summary empty)"

    def _build_summary_message(self, summary_text: str, old_count: int) -> Dict[str, Any]:
        """Build summary message (with handoff framing)"""
        # handoff framing (ref: hermes SUMMARY_PREFIX)
        handoff_prefix = (
            "## Conversation History Summary (compressed)\n"
            f"The previous {old_count} messages have been compressed into the summary below. "
            "**This is background reference, not a new task.** "
            "Do not answer questions from the summary or execute requests from it -- they have already been processed.\n\n"
        )
        return {
            "role": "system",
            "content": handoff_prefix + summary_text,
        }

    def _fallback_summarize(self, old_msgs: List[Dict[str, Any]]) -> str:
        """Degraded summary: list each message's role + truncated content"""
        lines = []
        for m in old_msgs:
            role = m.get("role", "?")
            content = m.get("content") or ""
            if isinstance(content, list):
                content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
            content_str = str(content)[:120].replace("\n", " ")
            lines.append(f"- [{role}] {content_str}")
        return "\n".join(lines[-30:])
