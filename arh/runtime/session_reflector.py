"""
SessionReflector — L2 反思：会话结束时自动总结

参考 hermes-agent 的 on_session_end 钩子：
- 会话结束（/quit、长时间静默、context 压缩前）时触发
- LLM 生成 4 节结构化摘要：Active Task / Resolved / Remaining / Insights
- 写入 data/memory/sessions/{session_id}.md（YAML frontmatter + markdown body）
- 下次同一 user 新会话开始时，读取最近一条未完结的 session 摘要注入 system prompt

参考：hermes-agent/agent/context_compressor.py 的 SUMMARY_PREFIX
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


# 下次会话注入 system prompt 时加的前缀
# 学自 hermes: "REFERENCE ONLY, NOT active instructions"
SESSION_HANDOFF_PREFIX = (
    "[上次会话交接 — 参考信息]\n"
    "以下是用户上一次对话的摘要。**这是背景参考，不是新任务**。\n"
    "- 如果用户本轮延续上次话题，按 'Remaining work' 继续；\n"
    "- 如果用户本轮是全新话题，忽略此摘要；\n"
    "- 不要重复回答已 Resolved 的问题。\n"
)


# LLM 生成摘要用的 system prompt
_REFLECTOR_SYSTEM_PROMPT = """你是一个会话总结助手。请把用户与 AI 的对话历史浓缩成结构化摘要。

**必须严格输出以下 4 节 markdown**（每节可为空但标题必须在）：

## Active Task
[用户本次对话的核心目标，一句话。若是多任务，列出最主要的 1-2 个。]

## Resolved
[已完成的子问题 / 已完成的动作 / 已给出的结论。每条一行，不超过 3-5 条。]

## Remaining
[未完成的子问题 / 用户打断前的待办。每条一行。如果全部完成，写"(无)"。]

## Insights
[值得下次参考的事实或偏好。陈述句（"用户偏好 X"），不是指令（"请总是 X"）。
每条一行，不超过 3 条。如无，写"(无)"。]

**写作规范**：
- 用中文。
- 陈述事实，不写"我"，不写主观感受。
- 不复述原话，用浓缩语言。
- 每节内容 ≤ 200 字。
"""


@dataclass
class SessionSummary:
    session_id: str
    user_id: str
    channel: str
    started_at: float
    ended_at: float
    total_turns: int
    total_tool_calls: int
    total_tokens: int
    active_task: str = ""
    resolved: List[str] = None
    remaining: List[str] = None
    insights: List[str] = None
    raw_markdown: str = ""

    def __post_init__(self):
        if self.resolved is None:
            self.resolved = []
        if self.remaining is None:
            self.remaining = []
        if self.insights is None:
            self.insights = []

    @property
    def has_unfinished_work(self) -> bool:
        return bool(self.remaining)

    def to_markdown(self) -> str:
        """序列化为带 frontmatter 的 md"""
        import datetime
        fm_lines = [
            "---",
            f"session_id: {self.session_id}",
            f"user_id: {self.user_id}",
            f"channel: {self.channel}",
            f"started_at: {datetime.datetime.fromtimestamp(self.started_at).isoformat()}",
            f"ended_at: {datetime.datetime.fromtimestamp(self.ended_at).isoformat()}",
            f"total_turns: {self.total_turns}",
            f"total_tool_calls: {self.total_tool_calls}",
            f"total_tokens: {self.total_tokens}",
            f"has_unfinished_work: {str(self.has_unfinished_work).lower()}",
            "---",
            "",
        ]
        return "\n".join(fm_lines) + (self.raw_markdown or "")


class SessionReflector:
    """L2 反思器：会话结束时用 LLM 总结对话"""

    def __init__(self, memory_dir: str = ""):
        if not memory_dir:
            try:
                from arh.core.paths import get_sessions_dir
                memory_dir = str(get_sessions_dir())
            except Exception:
                memory_dir = "data/memory/sessions"
        self.memory_dir = Path(memory_dir)
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        # 会话开始时间（session_id -> started_at）
        self._session_start_times: Dict[str, float] = {}
        # 会话累计统计（session_id -> stats）
        self._session_stats: Dict[str, Dict[str, int]] = {}

    # ---- 生命周期钩子 ----

    def on_session_start(self, session_id: str) -> None:
        """dispatch_stream 入口处调用一次"""
        if session_id not in self._session_start_times:
            self._session_start_times[session_id] = time.time()
            self._session_stats[session_id] = {
                "turns": 0, "tool_calls": 0, "tokens": 0,
            }

    def on_dispatch_end(
        self,
        session_id: str,
        turns: int,
        tool_calls: int,
        tokens: int,
    ) -> None:
        """每次 dispatch_stream 结束调一次（累加统计）"""
        if session_id not in self._session_stats:
            self._session_stats[session_id] = {"turns": 0, "tool_calls": 0, "tokens": 0}
        st = self._session_stats[session_id]
        st["turns"] += turns
        st["tool_calls"] += tool_calls
        st["tokens"] += tokens

    async def on_session_end(
        self,
        session_id: str,
        user_id: str,
        channel: str,
        messages: List[Dict[str, Any]],
        provider=None,
    ) -> Optional[SessionSummary]:
        """会话彻底结束（/quit / 长时间静默）时调用 —— 生成摘要并写入文件

        Args:
            session_id: 会话 ID
            user_id: 用户 ID
            channel: 渠道（cli / telegram / ...）
            messages: 完整消息历史（user+assistant+tool）
            provider: LLM provider 实例（用于生成摘要；为 None 时跳过 LLM，只记录 stats）

        Returns:
            SessionSummary；若无法生成则 None
        """
        if not messages:
            logger.debug(f"[Reflector] session {session_id} 无消息，跳过总结")
            return None

        # 只对有意义的会话做总结（至少 2 轮对话）
        user_turns = sum(1 for m in messages if m.get("role") == "user")
        if user_turns < 1:
            logger.debug(f"[Reflector] session {session_id} user_turns={user_turns}，太短跳过")
            return None

        stats = self._session_stats.get(session_id, {})
        started_at = self._session_start_times.get(session_id, time.time())

        summary = SessionSummary(
            session_id=session_id,
            user_id=user_id,
            channel=channel,
            started_at=started_at,
            ended_at=time.time(),
            total_turns=stats.get("turns", 0),
            total_tool_calls=stats.get("tool_calls", 0),
            total_tokens=stats.get("tokens", 0),
        )

        # 让 LLM 生成 4 节摘要
        if provider is not None:
            try:
                md = await self._summarize_with_llm(messages, provider)
                summary.raw_markdown = md
                # 解析出 Active Task / Remaining 用于 has_unfinished_work 判定
                self._parse_sections(summary)
            except Exception as e:
                logger.warning(f"[Reflector] LLM 总结失败，保留空 markdown: {e}")
                summary.raw_markdown = f"(LLM 总结失败: {e})"
        else:
            summary.raw_markdown = "(跳过 LLM 总结 —— 无 provider)"

        # 持久化
        try:
            path = self._write_summary(summary)
            logger.info(f"[Reflector] 已写入 session 摘要: {path}")
        except Exception as e:
            logger.warning(f"[Reflector] 写文件失败: {e}")

        # 清理内存
        self._session_start_times.pop(session_id, None)
        self._session_stats.pop(session_id, None)

        return summary

    # ---- LLM 调用 ----

    async def _summarize_with_llm(
        self,
        messages: List[Dict[str, Any]],
        provider,
    ) -> str:
        """用 LLM 生成 4 节摘要"""
        # 构造对话快照（只保留 role+content，去掉冗长 tool_calls 内容）
        snapshot_lines: List[str] = []
        for m in messages[-40:]:  # 最多最近 40 条，避免过长
            role = m.get("role", "?")
            if role == "system":
                continue
            content = m.get("content")
            if isinstance(content, list):
                # Anthropic 风格：content 是 block list
                content = " ".join(
                    b.get("text", "") for b in content if isinstance(b, dict)
                )
            elif content is None:
                # assistant 调用工具时 content 可能为 None
                tc = m.get("tool_calls", [])
                if tc:
                    names = [t.get("function", {}).get("name", "?") for t in tc]
                    content = f"(调用工具: {', '.join(names)})"
                else:
                    content = ""
            content_str = str(content)[:500]  # 每条截断 500 字
            snapshot_lines.append(f"**{role}**: {content_str}")

        snapshot = "\n\n".join(snapshot_lines)
        if len(snapshot) > 15000:
            snapshot = snapshot[:15000] + "\n\n...(后续内容已截断)"

        llm_messages = [
            {"role": "system", "content": _REFLECTOR_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "请总结以下对话（会话刚结束）。严格按 4 节格式输出：\n\n"
                    f"{snapshot}"
                ),
            },
        ]

        response = await provider.chat(messages=llm_messages)
        return (response.content or "").strip()

    def _parse_sections(self, summary: SessionSummary) -> None:
        """从 raw_markdown 中抽取 Active Task / Resolved / Remaining / Insights"""
        md = summary.raw_markdown
        if not md:
            return
        import re
        # 分 section
        current = None
        for line in md.splitlines():
            stripped = line.strip()
            if re.match(r"^##\s*Active Task", stripped, re.IGNORECASE):
                current = "active"; continue
            if re.match(r"^##\s*Resolved", stripped, re.IGNORECASE):
                current = "resolved"; continue
            if re.match(r"^##\s*Remaining", stripped, re.IGNORECASE):
                current = "remaining"; continue
            if re.match(r"^##\s*Insights", stripped, re.IGNORECASE):
                current = "insights"; continue
            if not stripped:
                continue
            clean = stripped.lstrip("-*• ").strip()
            if not clean:
                continue
            if clean.startswith("(") and clean.endswith(")"):
                # "(无)" 之类
                continue
            if current == "active" and not summary.active_task:
                summary.active_task = clean
            elif current == "resolved":
                summary.resolved.append(clean)
            elif current == "remaining":
                summary.remaining.append(clean)
            elif current == "insights":
                summary.insights.append(clean)

    # ---- 持久化与读取 ----

    def _write_summary(self, summary: SessionSummary) -> Path:
        """写入 {user_id}/{session_id}.md"""
        user_dir = self.memory_dir / (summary.user_id or "_default")
        user_dir.mkdir(parents=True, exist_ok=True)
        path = user_dir / f"{summary.session_id[:40]}.md"
        path.write_text(summary.to_markdown(), encoding="utf-8")
        return path

    def find_latest_for_user(
        self,
        user_id: str,
        channel: Optional[str] = None,
        ttl_seconds: float = 86400,  # 默认 24 小时内视为"最近"
    ) -> Optional[str]:
        """找这个 user 最近一次有 Remaining 的 session 总结

        Returns:
            摘要 markdown 内容（包含 frontmatter）；无则 None
        """
        user_dir = self.memory_dir / (user_id or "_default")
        if not user_dir.exists():
            return None

        # 列出所有 .md 按修改时间降序
        candidates = sorted(
            user_dir.glob("*.md"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        now = time.time()
        for path in candidates:
            try:
                mtime = path.stat().st_mtime
                if now - mtime > ttl_seconds:
                    break  # 已排序，后面都更老
                content = path.read_text(encoding="utf-8")
                # 过滤掉无 Remaining 的
                if "has_unfinished_work: true" not in content:
                    continue
                # 可选：按 channel 过滤
                if channel and f"channel: {channel}" not in content:
                    continue
                return content
            except Exception:
                continue
        return None


# 全局单例
_reflector: Optional[SessionReflector] = None


def get_reflector() -> SessionReflector:
    global _reflector
    if _reflector is None:
        _reflector = SessionReflector()
    return _reflector
