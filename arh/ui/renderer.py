"""
StreamEvent → Rich 渲染器

替代老的 adapter.render_stream_event 的 print-based 实现，
使用 Rich Console + Panel + Markdown + Rule 做更美观的输出。

参考：
- OpenClaw tool-execution.ts：工具块用状态背景色
- Claude Code StatusIcon：统一图标
- OpenHarness：Turn 分隔、tool 参数缩进
"""

import difflib
import time
from typing import Any, Dict, List, Optional

from rich.markdown import Markdown
from rich.panel import Panel
from rich.rule import Rule
from rich.text import Text
from rich.console import Group

from arh.ui.console import get_console
from arh.ui.icons import ICON, STATUS_ICON
from arh.ui.theme import COLORS
from arh.ui.shimmer import ShimmerSpinner, ThinkingAnimator, render_progress_bar


# 根据工具名选图标
_TOOL_ICON_MAP = {
    "read_file": ICON.FILE_READ,
    "write_file": ICON.FILE_WRITE,
    "edit_file": ICON.FILE_EDIT,
    "glob": ICON.FOLDER,
    "grep": ICON.SEARCH,
    "exec": ICON.EXEC,
    "process": ICON.PROCESS,
    "search_paper": ICON.SEARCH,
    "web_search": ICON.WEB,
    "web_fetch": ICON.WEB,
    "analyze_paper": "🔬",
    "crawl": "🕷",
    "research_recommend": "💡",
    "task_manage": ICON.PLAN,
    "spawn_subagent": "🤖",
    "run_skill": "🎯",
    "resume_task": ICON.CHECKPOINT,
    "exit_plan_mode": ICON.PLAN_DONE,
}


class StreamRenderer:
    """StreamEvent 美化渲染器"""

    def __init__(self, console=None, show_llm_turns: bool = True):
        self.console = console or get_console()
        self.show_llm_turns = show_llm_turns
        self._tool_start_times: Dict[str, float] = {}
        self._current_llm_start_time: Optional[float] = None
        self._in_turn: bool = False
        self._spinner: Optional[ShimmerSpinner] = None
        
    def _start_thinking_spinner(self) -> None:
        """Start thinking animation with dynamic cyan sparkles (Claude Code style)"""
        try:
            if self._spinner is None:
                # Use ThinkingAnimator for dynamic sparkle effect
                self._spinner = ThinkingAnimator(self.console, style="arh.shimmer_info")
                asyncio.create_task(self._spinner.start("Thinking..."))
        except Exception:
            pass
            
    def _stop_thinking_spinner(self) -> None:
        """Stop thinking spinner"""
        try:
            if self._spinner:
                self._spinner.stop()
                self._spinner = None
        except Exception:
            pass

    async def render(self, event) -> None:
        """渲染单个 StreamEvent"""
        from arh.core.stream_events import (
            StreamStart, StreamEnd, TextComplete, TextDelta,
            LLMCallStart, LLMCallEnd,
            ToolCallStart, ToolCallProgress, ToolCallComplete, ToolCallError,
            PlanModeEnter, PlanModeExit, PlanGateBlocked,
            MemoryRecall, Compaction,
            TurnStart, TurnEnd, AbortEvent, ErrorEvent,
        )

        c = self.console

        # ===== 会话边界 =====
        if isinstance(event, StreamStart):
            # 注：CLI 终端 prompt_toolkit ed经 echo 了用户输入
            # （形如 "ARH> ..."），这里再画一个 User Panel 会形成
            # "回声 + Panel" 的重复展示——所以默认不再渲染 User Panel。
            # WebSocket / 非交互渠道仍可通过 user_query 字段拿到原文。
            c.print()
            return

        if isinstance(event, StreamEnd):
            status_icon = ICON.OK if event.success else ICON.FAIL
            status_style = "arh.success" if event.success else "arh.error"
            footer = Text.from_markup(
                f"[{status_style}]{status_icon}[/] 共 "
                f"[arh.accent]{event.total_turns}[/] 轮 · "
                f"[arh.accent]{event.total_tool_calls}[/] 次工具 · "
                f"[arh.accent]{event.total_tokens}[/] tokens"
            )
            c.print(footer, justify="right")
            # ↓ Hermes 风格的上下文进度条（model · used/window · 进度 · 用时）
            try:
                bar = self._render_context_bar(event)
                if bar is not None:
                    c.print(bar)
            except Exception:
                pass
            c.print()
            return

        # ===== Turn 分隔 =====
        if isinstance(event, TurnStart):
            # 简化：只在第 2 轮起Display细 rule，首轮的 panel 自带分隔效果
            if self.show_llm_turns and event.turn > 1:
                c.print(Rule(
                    f"[arh.dim]Turn {event.turn}[/]",
                    style=COLORS["dim"],
                    align="left",
                ))
            self._in_turn = True
            return

        if isinstance(event, TurnEnd):
            self._in_turn = False
            return

        # ===== LLM 调用 =====
        if isinstance(event, LLMCallStart):
            self._current_llm_start_time = time.time()
            # Claude Code style: show thinking spinner
            self._start_thinking_spinner()
            return

        if isinstance(event, LLMCallEnd):
            # Stop thinking spinner (Claude Code style)
            self._stop_thinking_spinner()

            # 汇总一行：✓ Turn N · 3.6s · 11k tokens → 调用 3 个工具 / 文本回复
            tag = "调用工具" if event.has_tool_calls else "文本回复"
            tag_style = "arh.tool_name" if event.has_tool_calls else "arh.success"
            if self.show_llm_turns:
                c.print(
                    Text.from_markup(
                        f"  [arh.shimmer_primary]{ICON.THINKING_DONE}[/] "
                        f"[arh.dim]Turn {event.turn} · "
                        f"{event.duration_ms}ms · {event.tokens}t[/] "
                        f"[{tag_style}]→ {tag}[/]"
                    )
                )
            return

        # ===== 工具调用 =====
        if isinstance(event, ToolCallStart):
            self._tool_start_times[event.tool_call_id] = time.time()
            tool_icon = _TOOL_ICON_MAP.get(event.tool_name, ICON.TOOL)

            # exec / process：Claude Code style "● Bash(command)"
            if event.tool_name in ("exec", "process"):
                cmd = (event.args or {}).get("command", "")
                action = (event.args or {}).get("action", "")
                display = cmd or action or self._format_args(event.args)
                # Display完整命令（最多 300 字），超长截断
                if len(display) > 300:
                    display = display[:300] + "…"
                c.print(
                    Text.from_markup(
                        f"  [arh.accent]●[/] [arh.tool_name]Bash[/]"
                        f"[arh.muted]({self._escape(display)})[/]"
                    )
                )
                return

            # write_file / edit_file / read_file：Claude Code style "● Edit(path)"
            if event.tool_name in ("write_file", "edit_file", "read_file"):
                path = (event.args or {}).get("path", "")
                # Short name mapping (Claude Code style)
                short_name = {"write_file": "Write", "edit_file": "Edit", "read_file": "Read"}.get(event.tool_name, event.tool_name)
                c.print(
                    Text.from_markup(
                        f"  [arh.accent]●[/] [arh.tool_name]{short_name}[/]"
                        f"[arh.muted]({self._escape(path)})[/]"
                    )
                )
                return

            # 其他工具：Claude Code style "● tool_name(args)"
            args_str = self._format_args(event.args)
            c.print(
                Text.from_markup(
                    f"  [arh.accent]●[/] [arh.tool_name]{event.tool_name}[/]"
                    f"[arh.muted]({self._escape(args_str)})[/]"
                )
            )
            return

        if isinstance(event, ToolCallComplete):
            duration_ms = event.duration_ms or int(
                (time.time() - self._tool_start_times.get(event.tool_call_id, time.time())) * 1000
            )
            # 人性化耗时
            if duration_ms < 1000:
                dur_str = f"{duration_ms}ms"
            elif duration_ms < 60_000:
                dur_str = f"{duration_ms / 1000:.1f}s"
            else:
                dur_str = f"{duration_ms / 60_000:.1f}m"
            preview = event.output_preview[:100].replace("\n", " ")

            # Claude Code style: "  ⎿ <result preview>"
            if event.tool_name in ("exec", "process"):
                c.print(
                    Text.from_markup(
                        f"  [arh.dim]⎿[/] "
                        f"[arh.muted]{self._escape(preview)}[/]"
                    )
                )
                return

            # File tools: show additions/removals count like "38 additions and 16 removals"
            if event.tool_name in ("write_file", "edit_file"):
                old_content = getattr(event, 'old_content', None)
                new_content = getattr(event, 'new_content', None)
                filename = getattr(event, 'filename', '') or ''
                
                if old_content is not None and new_content is not None:
                    old_lines = (old_content or "").splitlines()
                    new_lines = (new_content or "").splitlines()
                    added = len(new_lines) - len(old_lines)
                    if added >= 0:
                        summary = f"{added} additions"
                    else:
                        summary = f"{abs(added)} removals"
                    c.print(
                        Text.from_markup(
                            f"  [arh.dim]⎿[/] [arh.muted]{self._escape(filename)} with {summary}[/]"
                        )
                    )
                    self._render_diff_panel(old_content, new_content, filename)
                else:
                    c.print(
                        Text.from_markup(
                            f"  [arh.dim]⎿[/] [arh.muted]{self._escape(preview)}[/]"
                        )
                    )
                return

            c.print(
                Text.from_markup(
                    f"  [arh.dim]⎿[/] "
                    f"[arh.muted]{self._escape(preview)}[/]"
                )
            )
            return

        if isinstance(event, ToolCallError):
            duration_ms = event.duration_ms or int(
                (time.time() - self._tool_start_times.get(event.tool_call_id, time.time())) * 1000
            )
            if duration_ms < 1000:
                dur_str = f"{duration_ms}ms"
            elif duration_ms < 60_000:
                dur_str = f"{duration_ms / 1000:.1f}s"
            else:
                dur_str = f"{duration_ms / 60_000:.1f}m"

            # Claude Code style: "  ⎿ <error preview>"
            c.print(
                Text.from_markup(
                    f"  [arh.dim]⎿[/] [arh.error]{self._escape(event.error[:120])}[/]"
                )
            )
            return

        if isinstance(event, ToolCallProgress):
            c.print(
                Text.from_markup(
                    f"        [arh.dim]{ICON.HOURGLASS} {self._escape(event.chunk[:90])}[/]"
                )
            )
            return

        # ===== Plan Mode =====
        if isinstance(event, PlanModeEnter):
            c.print(
                Panel(
                    Text.from_markup(
                        f"[arh.info]{event.reason}[/]\n"
                        f"[arh.muted]复杂任务需先 task_manage(create) + exit_plan_mode 审批才能执行写入工具[/]"
                    ),
                    title=f"[arh.panel_title]{ICON.PLAN} Plan Mode[/]",
                    title_align="left",
                    border_style=COLORS["info"],
                    padding=(0, 1),
                )
            )
            return

        if isinstance(event, PlanModeExit):
            c.print(
                Panel(
                    Text.from_markup(
                        f"[arh.accent]{event.plan_summary[:500]}[/]"
                    ),
                    title=f"[arh.panel_title_ok]{ICON.PLAN_DONE} Plan 批准 · 进入 Execute[/]",
                    title_align="left",
                    border_style=COLORS["success"],
                    padding=(0, 1),
                )
            )
            return

        if isinstance(event, PlanGateBlocked):
            c.print(
                Text.from_markup(
                    f"    [arh.warn]{ICON.WARN}[/] "
                    f"[arh.warn]Plan Gate 拦截[/] [arh.muted]{event.tool_name}: {event.reason[:80]}[/]"
                )
            )
            return

        # ===== 记忆 =====
        if isinstance(event, MemoryRecall):
            n = len(event.recalled_memories)
            items = ", ".join(m.get("name", "") for m in event.recalled_memories[:3])
            c.print(
                Text.from_markup(
                    f"  [arh.info]{ICON.MEMORY_RECALL}[/] "
                    f"[arh.muted]召回 {n} 条记忆: {items}[/]"
                )
            )
            return

        if isinstance(event, Compaction):
            c.print(
                Text.from_markup(
                    f"  [arh.warn]{ICON.COMPACT}[/] "
                    f"[arh.warn]上下文压缩[/] "
                    f"[arh.muted]{event.tokens_before} → {event.tokens_after} tokens "
                    f"(保留 {event.messages_kept} 条)[/]"
                )
            )
            return

        # ===== 回复补充（artifact 摘要 / 队列提示等） =====
        # is_amendment=True 表示对ed渲染的最终 reply 的轻量追加，
        # 不能再画完整 Panel（否则会出现"回复了两次"的观感）。
        if isinstance(event, TextComplete) and getattr(event, "is_amendment", False):
            body = (event.text or "").strip()
            if not body:
                return
            body_rich = self._plain_to_rich_text(body)
            c.print()
            c.print(Rule(
                f"[arh.dim]补充 · {ICON.ASSISTANT}[/]",
                style=COLORS["primary_dim"],
                align="left",
            ))
            c.print(body_rich)
            return

        # ===== 最终回复 =====
        if isinstance(event, TextComplete) and event.is_final:
            # 根据 format 区分渲染方式（避免命令表被 Markdown 渲染折行）
            fmt = getattr(event, "format", "markdown")

            # 防御：LLM 偶尔会Return空内容（max_tokens 用尽 / refusal /
            # 上下文过长被截断）。此时画一个空 Panel 会让用户以为程序卡死，
            # 改成显式的提示更友好。
            text_stripped = (event.text or "").strip()
            if not text_stripped:
                c.print()
                c.print(Panel(
                    Text.from_markup(
                        "[arh.warn]⚠ 模型Return空内容[/]\n"
                        "[arh.muted]可能原因：max_tokens ed用尽 / 上下文过长被截断 / "
                        "模型 refusal。\n建议：[/]\n"
                        "  [arh.muted]· `/compress` 压缩历史后 `/retry`[/]\n"
                        "  [arh.muted]· `/usage` 查看 token 使用情况[/]\n"
                        "  [arh.muted]· `/model` Switch model[/]"
                    ),
                    title=f"[arh.panel_title_fail]{ICON.ASSISTANT} ARH · 空回复[/]",
                    title_align="left",
                    border_style=COLORS["warn"],
                    padding=(0, 2),
                ))
                return

            if fmt == "plain":
                # 命令回复：预格式化等宽文本
                # 不走 Markdown；包一个紧凑的无标题 Panel，保留字体宽度
                text = event.text
                title_str = None
                body = text
                # 提取首行的 **标题** 作为 Panel 标题
                first_line, _, rest = text.partition("\n")
                first_line = first_line.strip()
                if first_line.startswith("**") and first_line.endswith("**"):
                    title_str = first_line.strip("* ").strip()
                    body = rest.lstrip("\n")
                elif first_line.startswith("#"):
                    title_str = first_line.lstrip("# ").strip()
                    body = rest.lstrip("\n")

                # 判断是否是"长命令文档"（/help 这类）
                # 特征：行数 >= 20 且多处出现 "── " 分类标记
                is_long_doc = (
                    body.count("\n") >= 20 or "── " in body
                )
                # 转成 Rich Text（保留对齐）
                body_rich = self._plain_to_rich_text(body)

                c.print()
                if is_long_doc:
                    # 长文档：不套 Panel，直接印（hermes /help 风格 —— 避免 Panel 折行中文）
                    # 注：Rule ed在模块顶层 import，不要在这里再 import 否则
                    # Python 会把 Rule 当成整个 render 方法的局部变量，
                    # 让前面分支（TurnStart 等）里引用 Rule 时抛 UnboundLocalError
                    c.print(Rule(
                        f"[arh.panel_title]{ICON.ASSISTANT} {title_str or 'ARH'}[/]",
                        style=COLORS["primary"],
                        align="left",
                    ))
                    c.print(body_rich)
                    c.print(Rule(style=COLORS["primary_dim"]))
                else:
                    # 短命令回复：包紧凑 Panel（标题+Info更美观）
                    panel_title = f"[arh.panel_title]{ICON.ASSISTANT} {title_str or 'ARH'}[/]"
                    c.print(
                        Panel(
                            body_rich,
                            title=panel_title,
                            title_align="left",
                            border_style=COLORS["primary"],
                            padding=(0, 2),
                        )
                    )
                return

            if fmt == "ansi":
                # ed含 ANSI 码（如彩色表格），不加 Panel 直接打
                c.print()
                c.print(event.text)
                return

            # 默认 markdown —— LLM 最终回复
            c.print()
            try:
                md = Markdown(event.text)
                c.print(
                    Panel(
                        md,
                        title=f"[arh.panel_title]{ICON.ASSISTANT} ARH[/]",
                        title_align="left",
                        border_style=COLORS["primary"],
                        padding=(1, 2),
                    )
                )
            except Exception:
                # Fallback: 纯文本
                c.print(
                    Panel(
                        event.text,
                        title=f"[arh.panel_title]{ICON.ASSISTANT} ARH[/]",
                        title_align="left",
                        border_style=COLORS["primary"],
                        padding=(1, 2),
                    )
                )
            return

        # ===== Error/中止 =====
        if isinstance(event, AbortEvent):
            c.print(
                Text.from_markup(
                    f"  [arh.error]{ICON.ABORT}[/] [arh.error]ed中止:[/] [arh.muted]{event.reason}[/]"
                )
            )
            return

        if isinstance(event, ErrorEvent):
            c.print(
                Panel(
                    Text(event.message, style=COLORS["error"]),
                    title=f"[arh.panel_title_fail]💥 Error [{event.stage}][/]",
                    title_align="left",
                    border_style=COLORS["error"],
                    padding=(0, 1),
                )
            )
            return

    def _render_context_bar(self, event):
        """Hermes 风格的底部状态条：
        ⚕ kimi-k2.6 │ 26.5K/262.1K │ [████░░░░░░] 40% │ 12 turns │ 13.4s

        从 StreamEnd + 当前 config 拼出。Failed时Return None（外层吞掉）。
        """
        try:
            from arh.core.config import get_config
            cfg = get_config()
            model = (getattr(cfg.llm, "model", "") or "?").split("/")[-1]
        except Exception:
            model = "?"

        # 从 provider 拿 context_window
        ctx_window = 0
        try:
            from arh.runtime.current import get_current_runtime
            rt = get_current_runtime()
            prov = getattr(rt, "_provider", None) if rt else None
            if prov is None:
                # 兜底：常见模型默认值，默认 1M
                prov_default = {
                    "kimi": 200_000, "minimax": 128_000,
                    "deepseek": 64_000, "gpt-4": 128_000,
                    "claude": 200_000, "qwen": 128_000,
                }
                for prefix, val in prov_default.items():
                    if prefix in model.lower():
                        ctx_window = val
                        break
                # 如果没有匹配，默认 1M
                if ctx_window == 0:
                    ctx_window = 1_000_000
            else:
                ctx_window = (
                    getattr(prov, "context_window", 0)
                    or getattr(getattr(prov, "model_info", None), "context_window", 0)
                    or 1_000_000  # 默认 1M
                )
        except Exception:
            pass

        used = max(0, getattr(event, "total_tokens", 0) or 0)
        if ctx_window <= 0:
            ctx_window = max(used * 4, 1_000_000)  # 兜底窗口 1M

        ratio = min(1.0, used / ctx_window)
        bar_width = 14
        filled = int(round(ratio * bar_width))
        bar = "█" * filled + "░" * (bar_width - filled)
        pct = int(ratio * 100)

        # 颜色按用量逐级红：< 50% 绿，50-80% 黄，> 80% 红
        if pct >= 80:
            bar_style = "arh.error"
        elif pct >= 50:
            bar_style = "arh.warn"
        else:
            bar_style = "arh.success"

        def fmt_mk(n: int) -> str:
            """Format numbers: < 1000 -> plain, < 1M -> K, >= 1M -> M"""
            if n >= 1_000_000:
                return f"{n / 1_000_000:.1f}M"
            elif n >= 10_000:
                return f"{n / 1_000:.1f}K"
            else:
                return str(n)

        sep = " │ "
        text = (
            f"  [arh.dim]⚕[/] [arh.tool_name]{self._escape(model)}[/]"
            f"{sep}[arh.muted]{fmt_mk(used)}/{fmt_mk(ctx_window)}[/]"
            f"{sep}[{bar_style}]\\[{bar}][/] [arh.muted]{pct}%[/]"
        )
        from rich.text import Text as _Text
        return _Text.from_markup(text)

    @staticmethod
    def _format_args(args: dict) -> str:
        """简化参数展示"""
        if not args:
            return ""
        # 优先展示关键 key
        for k in (
            "query", "topic", "command", "path", "url",
            "task", "action", "name", "subject", "pattern",
        ):
            if k in args and args[k]:
                v = str(args[k])
                short = v[:50] + "…" if len(v) > 50 else v
                return f"{k}={short!r}"
        first_key = next(iter(args))
        return f"{first_key}={str(args[first_key])[:40]!r}"

    @staticmethod
    def _escape(text: str) -> str:
        """把 Rich markup 特殊字符转义（防止用户输入包含 [ 被当成标签）"""
        if not text:
            return ""
        return str(text).replace("[", r"\[").replace("]", r"]")

    @staticmethod
    def _plain_to_rich_text(text: str):
        """把 plain 文本转成 Rich Text，保留：
        - 换行（不折行）
        - **bold** → 粗体
        - `code` → 彩色
        - 行首空格原样保留（等宽对齐）

        用于命令回复（/help 等）——不走 Markdown 渲染器，保持 Hermes 风格等宽表。
        """
        import re
        from rich.text import Text as _Text

        t = _Text(overflow="fold", no_wrap=False)
        code_color = COLORS.get("info", "cyan")
        bold_style = f"bold {COLORS.get('text_bright', 'white')}"
        pattern = re.compile(r"(`[^`]+?`|\*\*[^*]+?\*\*)")

        for line_idx, line in enumerate(text.split("\n")):
            if line_idx > 0:
                t.append("\n")
            pos = 0
            for m in pattern.finditer(line):
                if m.start() > pos:
                    t.append(line[pos:m.start()])
                token = m.group(0)
                if token.startswith("`"):
                    t.append(token[1:-1], style=code_color)
                else:  # **bold**
                    t.append(token[2:-2], style=bold_style)
                pos = m.end()
            if pos < len(line):
                t.append(line[pos:])
        return t


    # ========================
    # Additional Claude Code-style Enhancements
    # ========================

    def _render_progress_bar(self, progress: float, width: int = 20) -> str:
        """Render progress as a bar (Claude Code style)"""
        filled = int(progress * width)
        bar = "█" * filled + "░" * (width - filled)
        pct = int(progress * 100)
        return f"[{bar}] {pct}%"

    def _format_args_as_table(self, args: dict) -> str:
        """Format tool arguments as a compact table (Claude Code style)"""
        if not args:
            return ""

        lines = []
        for k, v in args.items():
            # Truncate long values
            v_str = str(v)
            if len(v_str) > 80:
                v_str = v_str[:77] + "..."
            lines.append(f"  [arh.tool_arg_key]{k}[/] = [arh.tool_arg_val]{v_str}[/]")

        return "\n".join(lines)

    def _render_file_diff(self, event) -> str:
        """Render file diff (Claude Code style)"""
        # Get file changes from event
        changes = getattr(event, 'changes', [])
        if not changes:
            return ""

        lines = []
        for change in changes:
            if change['type'] == 'added':
                lines.append(f"[arh.diff_added]+ {change['content']}[/]")
            elif change['type'] == 'removed':
                lines.append(f"[arh.diff_removed]- {change['content']}[/]")
            else:
                lines.append(f"  {change['content']}")

        return "\n".join(lines)

    def _generate_unified_diff(self, old_content: str, new_content: str, filename: str = "") -> List[str]:
        """Generate unified diff between old and new content"""
        old_lines = old_content.splitlines(keepends=True)
        new_lines = new_content.splitlines(keepends=True)

        diff = list(difflib.unified_diff(
            old_lines, new_lines,
            fromfile=f"a/{filename}" if filename else "a/original",
            tofile=f"b/{filename}" if filename else "b/modified",
            lineterm=""
        ))

        return diff

    def _render_diff_panel(self, old_content: str, new_content: str, filename: str = "") -> None:
        """Render a diff panel (Claude Code style with collapsible sections)"""
        diff_lines = self._generate_unified_diff(old_content, new_content, filename)

        if not diff_lines:
            return

        # Format diff lines with colors
        formatted_lines = []
        for line in diff_lines:
            if line.startswith("+++"):
                formatted_lines.append(f"[arh.diff_added]{line}[/]")
            elif line.startswith("---"):
                formatted_lines.append(f"[arh.diff_removed]{line}[/]")
            elif line.startswith("+"):
                formatted_lines.append(f"[arh.diff_added]{line}[/]")
            elif line.startswith("-"):
                formatted_lines.append(f"[arh.diff_removed]{line}[/]")
            elif line.startswith("@@"):
                formatted_lines.append(f"[arh.info]{line}[/]")
            else:
                formatted_lines.append(line)

        # Collapse if too many lines (Claude Code style)
        max_visible = 20
        if len(formatted_lines) > max_visible:
            visible = formatted_lines[:max_visible]
            visible.append(f"[arh.dim]... {len(formatted_lines) - max_visible} more lines (Press Ctrl+O to expand)[/]")
            formatted = "\n".join(visible)
        else:
            formatted = "\n".join(formatted_lines)

        # Display in a panel
        self.console.print(Panel(
            formatted,
            title=f"[arh.panel_title]📝 Diff: {filename}[/]" if filename else "[arh.panel_title]📝 File Diff[/]",
            title_align="left",
            border_style=COLORS["info"],
            padding=(0, 1),
        ))
