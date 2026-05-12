"""
SessionReflector — L2 反思：会话end时自动总结

参考 hermes-agent 's on_session_end 钩子：
- 会话end（/quit、长time静默、context compress前）时触发
- LLM generate 4 节结构化摘要：Active Task / Resolved / Remaining / Insights
- write data/memory/sessions/{session_id}.md（YAML frontmatter + markdown body）
- 下次同一 user 新会话start时，read最近一条未完结's session 摘要注入 system prompt

参考：hermes-agent/agent/context_compressor.py 's SUMMARY_PREFIX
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


# 下次会话注入 system prompt 时加's前缀
# 学自 hermes: "REFERENCE ONLY, NOT active instructions"
SESSION_HANDOFF_PREFIX = (
    "[上次会话交接 — 参考info]\n"
    "以下is用户上一次对话's摘要。**这is背景参考，notis新task**。\n"
    "- if用户本轮延续上次话题，按 'Remaining work' continue；\n"
    "- if用户本轮is全新话题，ignore此摘要；\n"
    "- not要duplicate回答已 Resolved 's问题。\n"
)


# LLM generate摘要用's system prompt
_REFLECTOR_SYSTEM_PROMPT = """你is一个会话总结助手。请把用户with AI 's对话历史浓缩成结构化摘要。

**required严格output以下 4 节 markdown**（每节可为None但titlerequiredin）：

## Active Task
[用户本次对话's核心目标，一句话。若is多task，column出最主要's 1-2 个。]

## Resolved
[已complete's子问题 / 已complete's动作 / 已给出's结论。每条一row，not超ed 3-5 条。]

## Remaining
[未complete's子问题 / 用户打断前's待办。每条一row。if全部complete，写"(无)"。]

## Insights
[value得下次参考's事实or偏好。陈述句（"用户偏好 X"），notis指令（"请总is X"）。
每条一row，not超ed 3 条。如无，写"(无)"。]

**写作规范**：
- 用中文。
- 陈述事实，not写"我"，not写主观感受。
- not复述原话，用浓缩语言。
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
        """序column化为带 frontmatter 's md"""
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
    """L2 反思器：会话end时用 LLM 总结对话"""

    def __init__(self, memory_dir: str = ""):
        if not memory_dir:
            try:
                from arh.core.paths import get_sessions_dir
                memory_dir = str(get_sessions_dir())
            except Exception:
                memory_dir = "data/memory/sessions"
        self.memory_dir = Path(memory_dir)
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        # 会话starttime（session_id -> started_at）
        self._session_start_times: Dict[str, float] = {}
        # 会话累计统计（session_id -> stats）
        self._session_stats: Dict[str, Dict[str, int]] = {}

    # ---- 生命周期钩子 ----

    def on_session_start(self, session_id: str) -> None:
        """dispatch_stream 入口处call一次"""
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
        """每次 dispatch_stream end调一次（累加统计）"""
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
        """会话彻底end（/quit / 长time静默）时call —— generate摘要并writefile

        Args:
            session_id: 会话 ID
            user_id: 用户 ID
            channel: 渠道（cli / telegram / ...）
            messages: 完整消息历史（user+assistant+tool）
            provider: LLM provider instance（用于generate摘要；为 None 时skip LLM，只记录 stats）

        Returns:
            SessionSummary；若无法generate则 None
        """
        if not messages:
            logger.debug(f"[Reflector] session {session_id} 无消息，skip总结")
            return None

        # 只对有意义's会话做总结（至少 2 轮对话）
        user_turns = sum(1 for m in messages if m.get("role") == "user")
        if user_turns < 1:
            logger.debug(f"[Reflector] session {session_id} user_turns={user_turns}，太短skip")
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

        # 让 LLM generate 4 节摘要
        if provider is not None:
            try:
                md = await self._summarize_with_llm(messages, provider)
                summary.raw_markdown = md
                # parse出 Active Task / Remaining 用于 has_unfinished_work 判定
                self._parse_sections(summary)
            except Exception as e:
                logger.warning(f"[Reflector] LLM 总结failed，保留None markdown: {e}")
                summary.raw_markdown = f"(LLM 总结failed: {e})"
        else:
            summary.raw_markdown = "(skip LLM 总结 —— 无 provider)"

        # 持久化
        try:
            path = self._write_summary(summary)
            logger.info(f"[Reflector] 已write session 摘要: {path}")
        except Exception as e:
            logger.warning(f"[Reflector] 写filefailed: {e}")

        # 清理memory
        self._session_start_times.pop(session_id, None)
        self._session_stats.pop(session_id, None)

        return summary

    # ---- LLM call ----

    async def _summarize_with_llm(
        self,
        messages: List[Dict[str, Any]],
        provider,
    ) -> str:
        """用 LLM generate 4 节摘要"""
        # 构造对话快照（只保留 role+content，去掉冗长 tool_calls 内容）
        snapshot_lines: List[str] = []
        for m in messages[-40:]:  # 最多最近 40 条，避免ed长
            role = m.get("role", "?")
            if role == "system":
                continue
            content = m.get("content")
            if isinstance(content, list):
                # Anthropic 风格：content is block list
                content = " ".join(
                    b.get("text", "") for b in content if isinstance(b, dict)
                )
            elif content is None:
                # assistant calltool时 content 可能为 None
                tc = m.get("tool_calls", [])
                if tc:
                    names = [t.get("function", {}).get("name", "?") for t in tc]
                    content = f"(calltool: {', '.join(names)})"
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
                    "请总结以下对话（会话刚end）。严格按 4 节formatoutput：\n\n"
                    f"{snapshot}"
                ),
            },
        ]

        response = await provider.chat(messages=llm_messages)
        return (response.content or "").strip()

    def _parse_sections(self, summary: SessionSummary) -> None:
        """from raw_markdown 中抽取 Active Task / Resolved / Remaining / Insights"""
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
                # "(无)" 之class
                continue
            if current == "active" and not summary.active_task:
                summary.active_task = clean
            elif current == "resolved":
                summary.resolved.append(clean)
            elif current == "remaining":
                summary.remaining.append(clean)
            elif current == "insights":
                summary.insights.append(clean)

    # ---- 持久化withread ----

    def _write_summary(self, summary: SessionSummary) -> Path:
        """write {user_id}/{session_id}.md"""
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
        """找这个 user 最近一次有 Remaining 's session 总结

        Returns:
            摘要 markdown 内容（包含 frontmatter）；无则 None
        """
        user_dir = self.memory_dir / (user_id or "_default")
        if not user_dir.exists():
            return None

        # column出所有 .md 按修改time降序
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
                    break  # 已sort，后面都更老
                content = path.read_text(encoding="utf-8")
                # filter掉无 Remaining 's
                if "has_unfinished_work: true" not in content:
                    continue
                # optional：按 channel filter
                if channel and f"channel: {channel}" not in content:
                    continue
                return content
            except Exception:
                continue
        return None


# global单例
_reflector: Optional[SessionReflector] = None


def get_reflector() -> SessionReflector:
    global _reflector
    if _reflector is None:
        _reflector = SessionReflector()
    return _reflector
