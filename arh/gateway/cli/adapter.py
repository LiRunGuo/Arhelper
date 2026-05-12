"""
CLI interaction adapter

Provides a command-line interaction method as the most basic message channel.
Also provides the CLI implementation of ApprovalGate: dangerous/non-whitelist commands
prompt [y/N] confirmation in the terminal.

Input stack:
- Prefer prompt_toolkit (supports line editing, command history, up/down arrows, Ctrl+A/E/W/U)
- Falls back to input() when unavailable (compatibility fallback, no line editing)

References OpenHarness' InputSession design.
"""

import asyncio
import os
from pathlib import Path
from typing import Any, Dict, Optional

from arh.gateway.base import (
    AdapterStatus,
    BaseAdapter,
    ChannelCapabilities,
    ChatType,
    MessageNormalizeMixin,
    OutboundMixin,
    StreamingMixin,
    UnifiedMessage,
)
from arh.core.logger import get_logger

logger = get_logger(__name__)


# History file location (prefer ARH_HOME/.cli_history, fallback ~/.arh_cli_history)
try:
    from arh.core.paths import get_history_path
    _DEFAULT_HISTORY_PATH = str(get_history_path())
except Exception:
    _DEFAULT_HISTORY_PATH = os.path.expanduser("~/.arh_cli_history")


def _try_load_prompt_session(
    history_path: str = _DEFAULT_HISTORY_PATH,
    completer=None,
    auto_suggest=None,
    multiline: bool = True,
):
    """Try to construct a prompt_toolkit PromptSession, return None on failure

    Args:
        history_path: Command history file
        completer: CommandCompleter instance (menu completion)
        auto_suggest: CommandAutoSuggest instance (gray ghost text)
        multiline: Whether to enable multiline mode
            - True: Enter submits directly; Alt+Enter / Esc+Enter / Ctrl+J inserts newline
              (Hermes/Claude Code/most CLI default behavior, intuitive)
            - False: Pure single-line mode (no newlines allowed)
    """
    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.history import FileHistory
        from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
        from prompt_toolkit.styles import Style
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.formatted_text import FormattedText
        import shutil as _shutil

        Path(history_path).parent.mkdir(parents=True, exist_ok=True)

        style = Style.from_dict({
            "prompt": "ansicyan bold",
            "auto-suggestion": "fg:#888888 italic",
            "bottom-toolbar": "noreverse",
            "bottom-toolbar.text": "fg:#6b7280",
        })

        def _bottom_rule():
            """Build a dim full-width horizontal rule for the bottom toolbar.

            Re-evaluated by prompt_toolkit on every render, so terminal-resize
            yields the correct width.
            """
            try:
                cols = _shutil.get_terminal_size(fallback=(80, 24)).columns
            except Exception:
                cols = 80
            return FormattedText([("class:bottom-toolbar.text", "─" * max(cols, 20))])

        # Default history-based AutoSuggest fallback
        history_suggest = AutoSuggestFromHistory()
        if auto_suggest is None:
            auto_suggest = history_suggest

        # Smart Enter behavior (multiline mode + default Enter submits):
        # - Enter            -> Submit (intuitive)
        # - Alt+Enter        -> Newline (multiline mode)
        # - Esc, Enter       -> Newline (compatible with vim users)
        # - Ctrl+J           -> Newline (POSIX terminal standard)
        # - Ctrl+D on empty  -> EOF exit
        kb = None
        if multiline:
            kb = KeyBindings()

            @kb.add("enter")
            def _enter(event):
                """Enter submits directly, regardless of multiline mode"""
                event.current_buffer.validate_and_handle()

            @kb.add("escape", "enter")
            def _esc_enter(event):
                """Esc+Enter inserts newline in multiline mode (vim user expectation)"""
                event.current_buffer.insert_text("\n")

            # Alt+Enter is equivalent to ESC+Enter on most terminals, prompt_toolkit auto-detects
            # Ctrl+J is LF (\n), prompt_toolkit inserts newline by default

            @kb.add("c-d")
            def _ctrl_d(event):
                if event.current_buffer.text:
                    event.current_buffer.validate_and_handle()
                else:
                    event.app.exit(exception=EOFError)

        session = PromptSession(
            history=FileHistory(history_path),
            auto_suggest=auto_suggest,
            completer=completer,
            complete_while_typing=True,
            style=style,
            mouse_support=False,
            multiline=multiline,
            key_bindings=kb,
            # Don't reserve any vertical space for the completion menu
            # (default is 8 lines — would make the input box look "tall"
            # even when no completions are showing).
            reserve_space_for_menu=0,
            # Render a dim full-width horizontal rule directly below the input
            # buffer. prompt_toolkit re-renders this whenever the input
            # repaints (typing / resize) and "promotes" it into scrollback
            # together with the prompt when the user submits.
            bottom_toolbar=lambda: _bottom_rule(),
        )
        return session
    except ImportError:
        logger.warning("prompt_toolkit not installed, CLI input will degrade to bare input(). Recommended: pip install prompt_toolkit")
        return None
    except Exception as e:
        logger.warning(f"prompt_toolkit initialization failed ({e}), degrading to input()")
        return None


class CLIAdapter(BaseAdapter, OutboundMixin, StreamingMixin, MessageNormalizeMixin):
    """Command-line interaction adapter

    Implements OutboundMixin and StreamingMixin,
    supports Markdown formatted output and streaming display.

    Approval support: uses cli_approval_callback() to let ApprovalGate pop up a confirmation in the terminal.
    """

    channel_name = "cli"

    @property
    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            chat_types=[ChatType.DM],
            streaming=True,
            markdown=True,
        )

    async def init(self) -> None:
        logger.info("CLI adapter initialized")

        # Command completer provider (lazy binding -- gateway injects during register_stream_callback)
        self._command_provider = None  # Optional[Callable[[], Iterable[str]]]
        self._skill_provider = None    # Optional[Callable[[], Iterable[str]]]

        # Line editing/history/completion -- prefer prompt_toolkit
        # Note: PromptSession is created in start_listening (router is ready by then to get command list)
        self._prompt_session = None

        # Generate a unique chat_id each CLI launch to prevent session state leaks across sessions
        # (Old implementation hardcoded "cli_session" -> session_id always cli:cli_user:cli_session
        # -> tasks/conversations/memories shared across launches -> severe "hallucination" trigger)
        # Following hermes-agent: timestamp + 6 char uuid (human-readable + machine-unique)
        # Supports ARH_RESUME_SESSION env var / --resume CLI arg for explicit session recovery
        import os as _os
        import uuid as _uuid
        from datetime import datetime as _dt
        resume = (_os.environ.get("ARH_RESUME_SESSION") or "").strip()
        if resume:
            self._cli_chat_id = resume
            self._cli_resumed = True
            logger.info(f"[CLI] Resumed old session chat_id={resume}")
        else:
            self._cli_chat_id = (
                _dt.now().strftime("%Y%m%d_%H%M%S")
                + "_"
                + _uuid.uuid4().hex[:6]
            )
            self._cli_resumed = False
            logger.info(f"[CLI] New session chat_id={self._cli_chat_id}")

        # Initialize Rich renderer
        try:
            from arh.ui.renderer import StreamRenderer
            from arh.ui.console import get_console
            self._stream_renderer = StreamRenderer(console=get_console(), show_llm_turns=True)
            logger.info("CLI output enabled with Rich rendering (Lobster theme)")
        except Exception as e:
            self._stream_renderer = None
            logger.warning(f"Rich renderer initialization failed, degrading to plain print: {e}")

        # Welcome screen is deferred to start_listening() to avoid interleaving with gateway startup logs

        # Note: no longer subscribing to event_bus.tool_call.* -- StreamRenderer handles
        # unified rendering via StreamEvent, preventing tool calls from being printed twice.

    def set_command_provider(self, provider) -> None:
        """Inject command list provider (called by gateway, used for auto-completion)"""
        self._command_provider = provider

    def set_skill_provider(self, provider) -> None:
        """Inject skill list provider (used for completion of /<skill-name>)"""
        self._skill_provider = provider

    def _print_welcome(self) -> None:
        """Print a beautiful welcome screen (ref: hermes-agent startup: Logo + Tools + Skills + config)"""
        try:
            from arh.ui.console import get_console
            from arh.ui.icons import ICON
            from arh.ui.theme import COLORS
            from arh.core.config import get_config
            from rich.panel import Panel
            from rich.text import Text
            from rich.table import Table
            from rich.console import Group
            from rich.columns import Columns
            import os
            import random

            c = get_console()
            cfg = get_config()

            # -- 1) ASCII Logo --
            logo = Text()
            logo.append("  █████╗ ██████╗ ██╗  ██╗\n", style=f"bold {COLORS['primary']}")
            logo.append(" ██╔══██╗██╔══██╗██║  ██║\n", style=f"bold {COLORS['primary']}")
            logo.append(" ███████║██████╔╝███████║\n", style=f"bold {COLORS['primary_bright']}")
            logo.append(" ██╔══██║██╔══██╗██╔══██║\n", style=f"bold {COLORS['primary_bright']}")
            logo.append(" ██║  ██║██║  ██║██║  ██║\n", style=f"bold {COLORS['primary_dim']}")
            logo.append(" ╚═╝  ╚═╝╚═╝  ╚═╝╚═╝  ╚═╝", style=f"bold {COLORS['primary_dim']}")

            # -- 2) Current config info (right of logo) --
            # Use the real chat_id (i.e., timestamp+uuid generated in init()),
            # not fake datetime.now() data -- otherwise the Session label the user sees
            # is completely decoupled from the actual session_id recorded by task_store / conversation.
            sess_id = getattr(self, "_cli_chat_id", "?")
            if getattr(self, "_cli_resumed", False):
                sess_label = f"{sess_id} (resumed)"
            else:
                sess_label = sess_id
            info = Text()
            info.append("\n")
            info.append("   AI Research Helper\n", style=f"bold {COLORS['text_bright']}")
            info.append("   Self-Driving Research Agent\n\n", style=COLORS["muted"])
            info.append(f"   {cfg.llm.model}\n", style=COLORS["info"])
            info.append(f"   {cfg.llm.provider}\n\n", style=COLORS["muted"])
            cwd_short = os.getcwd()
            if len(cwd_short) > 50:
                cwd_short = chr(8230) + cwd_short[-49:]
            info.append(f"   {chr(128194)} {cwd_short}\n", style=COLORS["dim"])
            info.append(f"   {chr(128279)} Session: {sess_label}", style=COLORS["dim"])

            # -- 3) Tools list (from registry) --
            try:
                from arh.tools.registry import tool_registry
                # Ensure auto_discover has run
                if not tool_registry.list_tools():
                    tool_registry.auto_discover()
                tool_names = sorted(tool_registry.list_tools())
            except Exception:
                tool_names = []

            tools_text = Text()
            tools_text.append("Available Tools\n", style=f"bold {COLORS['text_bright']}")
            # Display in rows, 3-4 per row
            if tool_names:
                chunks = []
                for i in range(0, len(tool_names), 3):
                    chunks.append("  ".join(tool_names[i:i+3]))
                for chunk in chunks[:6]:
                    tools_text.append(f"  {chunk}\n", style=COLORS["muted"])
                remaining = len(tool_names) - 6 * 3
                if remaining > 0:
                    tools_text.append(f"  (... {remaining} more tools)\n", style=COLORS["dim"])

            # -- 4) Skills list (grouped or full list) --
            try:
                from arh.skills.loader import skill_loader
                skill_names = sorted(skill_loader.list_skills())
            except Exception:
                skill_names = []

            skills_text = Text()
            skills_text.append("\nAvailable Skills\n", style=f"bold {COLORS['text_bright']}")
            # Simple grouping by category
            categories = {
                "research": ["arxiv", "topic_research", "trend_analysis",
                             "paper_deep_dive", "daily_digest"],
                "software": ["writing_plans", "systematic_debugging",
                             "test_driven_development", "github_code_review",
                             "codebase_inspection"],
                "documents": ["ocr_documents"],
                "learned": [],
            }
            # Determine each skill's category + learned
            for name in skill_names:
                skill = skill_loader.get(name)
                if skill and "learned" in (getattr(skill, "file_path", "") or ""):
                    categories["learned"].append(name)

            for cat, items in categories.items():
                items_in = [n for n in items if n in skill_names or "learned" in cat]
                if not items_in:
                    continue
                # Category title on its own line; each skill indented on its own line
                # to prevent long lines from being truncated outside the Panel on narrow terminals.
                skills_text.append(f"  {cat}\n", style=COLORS["info"])
                # Show at most 8 per category, fold the rest (+N)
                shown = items_in[:8]
                for n in shown:
                    skills_text.append(f"    - {n}\n", style=COLORS["muted"])
                if len(items_in) > len(shown):
                    skills_text.append(
                        f"    +{len(items_in) - len(shown)} more...\n",
                        style=COLORS["dim"],
                    )

            # -- 5) Random tip --
            tips = [
                "Type `/arxiv <keywords>` to search papers directly",
                "Type `/help` to see all commands",
                "Type `/mode plan` to enter Plan mode (write tools will be blocked)",
                "Type `a` to permanently approve similar exec commands",
                "Type `Alt+Enter` to insert a newline (multiline prompt)",
                "Skills are auto-extracted to arh/skills/learned/ upon task completion",
                "Type `/usage` to view session cost",
                "Type `/queue <prompt>` to queue the next round",
            ]
            tip_text = Text()
            tip_text.append("\n", style=COLORS["primary"])
            tip_text.append("Tip: ", style=f"bold {COLORS['text_bright']}")
            tip_text.append(random.choice(tips), style=COLORS["muted"])

            # -- 6) Stats line --
            stat = Text()
            stat.append("\n")
            stat.append(f"{len(tool_names)} tools", style=COLORS["info"])
            stat.append(" . ", style=COLORS["dim"])
            stat.append(f"{len(skill_names)} skills", style=COLORS["info"])
            stat.append(" . ", style=COLORS["dim"])
            stat.append("/help ", style=COLORS["primary"])
            stat.append("for commands", style=COLORS["dim"])

            # -- 7) Assemble Panel --
            # Left: logo + info, Right: tools + skills
            left = Text.assemble(logo, info)
            right = Text.assemble(tools_text, skills_text)

            # Use Table for 2-column layout; right column overflow=fold to prevent long lines from being cut outside Panel
            tbl = Table.grid(padding=(0, 2), expand=True)
            tbl.add_column(width=34, no_wrap=False, overflow="fold")
            tbl.add_column(no_wrap=False, overflow="fold", ratio=1)
            tbl.add_row(left, right)

            import importlib
            try:
                arh_version = importlib.import_module("arh").__version__
            except Exception:
                arh_version = "0.1.0"

            c.print(Panel(
                Group(tbl, stat),
                border_style=COLORS['primary'],
                padding=(0, 1),
                title=f"[{COLORS['primary']}]ARH v{arh_version} . AI Research Helper[/]",
                title_align="center",
            ))
            c.print(tip_text)
        except Exception as e:
            logger.debug(f"Welcome screen rendering failed: {e}")

    def _print_status_line(self) -> None:
        """Print a brief ready-status line (mimics claude-code: Model . Provider . Ready)"""
        try:
            from arh.ui.console import get_console
            from arh.ui.icons import ICON
            from arh.ui.theme import COLORS
            from arh.core.config import get_config
            from rich.text import Text

            cfg = get_config()
            model = getattr(cfg.llm, "model", "") or "-"
            provider = getattr(cfg.llm, "provider", "") or "-"

            # Read provider health status
            status_icon = ICON.OK
            status_style = COLORS["success"]
            try:
                from arh.llm.provider_registry import provider_registry
                info = provider_registry.get(provider)
                if info is not None and info.status not in ("healthy",):
                    status_icon = ICON.WARN
                    status_style = COLORS["warn"]
            except Exception:
                pass

            line = Text()
            line.append(f" {status_icon} ", style=status_style)
            line.append("Ready", style=f"bold {COLORS['success']}")
            line.append("  .  ", style=COLORS["dim"])
            line.append(provider, style=COLORS["info"])
            line.append("  .  ", style=COLORS["dim"])
            line.append(model, style=COLORS["muted"])
            line.append("  .  ", style=COLORS["dim"])
            line.append("logs: logs/arh.log", style=COLORS["dim"])

            c = get_console()
            c.print(line)
            c.print()
        except Exception as e:
            logger.debug(f"Status line rendering failed: {e}")

    async def render_stream_event(self, event) -> None:
        """Render a StreamEvent to the terminal

        Prefer Rich renderer (beautiful, themed); fall back to print when unavailable.
        A single event rendering failure does not interrupt the entire stream --
        so one event error won't cause all subsequent events to be lost.
        """
        try:
            if getattr(self, "_stream_renderer", None) is not None:
                await self._stream_renderer.render(event)
            else:
                await self._fallback_render(event)
        except Exception as e:
            # Don't let a single event's render error break the entire stream.
            # Note: warning is delivered by the console handler (default level WARNING),
            # so only a brief summary is given here; full traceback goes to debug level,
            # writing only to logs/arh.log (FileHandler) to avoid spamming the user's screen.
            logger.warning(
                f"Rendering event {type(event).__name__} failed (does not affect subsequent events): {e}"
            )
            logger.debug(
                f"Rendering event {type(event).__name__} failed traceback:",
                exc_info=True,
            )
            # Try fallback
            try:
                await self._fallback_render(event)
            except Exception:
                pass

    async def _fallback_render(self, event) -> None:
        """Degraded rendering (does not depend on Rich)"""
        from arh.core.stream_events import (
            StreamStart, StreamEnd, TextComplete, TextDelta,
            LLMCallStart, LLMCallEnd,
            ToolCallStart, ToolCallProgress, ToolCallComplete, ToolCallError,
            PlanModeEnter, PlanModeExit, PlanGateBlocked,
            MemoryRecall, Compaction,
            TurnStart, TurnEnd, AbortEvent, ErrorEvent,
        )
        if isinstance(event, StreamStart):
            print(f"\n{chr(9484)}{chr(9472)} ARH processing: {event.user_query[:60]}", flush=True)
        elif isinstance(event, TurnStart):
            print(f"| {chr(8212)}{chr(8212)}{chr(8212)} Turn {event.turn} {chr(8212)}{chr(8212)}{chr(8212)}", flush=True)
        elif isinstance(event, LLMCallStart):
            print(f"| {chr(9207)} LLM thinking... (model={event.model}, msgs={event.message_count})", flush=True)
        elif isinstance(event, LLMCallEnd):
            note = "-> calling tools" if event.has_tool_calls else "-> text response"
            print(f"| {chr(9209)} LLM done ({event.duration_ms}ms, {event.tokens} tokens) {note}", flush=True)
        elif isinstance(event, ToolCallStart):
            args_str = self._summarize_args(event.args)
            print(f"|   {chr(128295)} [{event.tool_name}] {args_str}", flush=True)
        elif isinstance(event, ToolCallProgress):
            print(f"|      {chr(9203)} {event.chunk[:80]}", flush=True)
        elif isinstance(event, ToolCallComplete):
            print(f"|   {chr(10004)} [{event.tool_name}] done ({event.duration_ms}ms)", flush=True)
        elif isinstance(event, ToolCallError):
            print(f"|   {chr(10008)} [{event.tool_name}] failed [{event.error_category or '?'}]: {event.error[:80]}", flush=True)
        elif isinstance(event, PlanModeEnter):
            print(f"| {chr(128203)} Entering Plan mode: {event.reason}", flush=True)
        elif isinstance(event, PlanModeExit):
            print(f"| {chr(9654)} Exiting Plan, executing: {event.plan_summary[:100]}", flush=True)
        elif isinstance(event, PlanGateBlocked):
            print(f"| {chr(128683)} Tool [{event.tool_name}] blocked by Plan: {event.reason}", flush=True)
        elif isinstance(event, MemoryRecall):
            n = len(event.recalled_memories)
            print(f"| {chr(129504)} Recalled {n} memories: {event.query[:50]}", flush=True)
        elif isinstance(event, Compaction):
            print(f"| {chr(128230)} Context compressed: {event.tokens_before} -> {event.tokens_after} tokens", flush=True)
        elif isinstance(event, TextComplete) and event.is_final:
            print(f"|\n{chr(9492)}{chr(9472)} Final response:\n\n{event.text}\n", flush=True)
        elif isinstance(event, TextComplete) and getattr(event, "is_amendment", False):
            # Supplementary content (artifact summaries, etc.) -- don't repeat entire reply
            body = (event.text or "").strip()
            if body:
                print(f"\n-- Supplement --\n{body}\n", flush=True)
        elif isinstance(event, AbortEvent):
            print(f"| {chr(9947)} Aborted: {event.reason}", flush=True)
        elif isinstance(event, ErrorEvent):
            print(f"| {chr(128721)} Error [{event.stage}]: {event.message}", flush=True)
        elif isinstance(event, StreamEnd):
            status = chr(10003) if event.success else chr(10007)
            print(f"   {status} {event.total_turns} turns / {event.total_tool_calls} tools / {event.total_tokens} tokens\n", flush=True)
        elif isinstance(event, TurnEnd):
            pass

    @staticmethod
    def _summarize_args(args: dict) -> str:
        if not args:
            return ""
        for k in ("query", "topic", "command", "path", "url", "task", "action", "name", "subject", "pattern"):
            if k in args and args[k]:
                v = str(args[k])
                return f"{k}={v[:50]!r}" + ("..." if len(v) > 50 else "")
        first_key = next(iter(args))
        return f"{first_key}={str(args[first_key])[:40]!r}"

    async def _on_tool_start(self, data: dict) -> None:
        """Print a hint line when tool call starts (compatibility path, triggered by event_bus)"""
        name = data.get("name", "?")
        summary = data.get("summary", "") or ""
        args = data.get("args", {}) or {}
        arg_hint = ""
        for k in ("query", "topic", "command", "path", "url", "task", "action", "name", "subject"):
            if k in args and args[k]:
                v = str(args[k])
                arg_hint = f" {k}={v[:60]!r}" + ("..." if len(v) > 60 else "")
                break
        print(f"  {chr(9881)} [{name}]{arg_hint}  ({summary})", flush=True)

    async def _on_tool_end(self, data: dict) -> None:
        name = data.get("name", "?")
        is_error = data.get("is_error", False)
        if is_error:
            cat = data.get("error_category", "")
            preview = data.get("output_preview", "")[:80]
            print(f"  {chr(10007)} [{name}] failed [{cat}]: {preview}", flush=True)
        else:
            preview = data.get("output_preview", "")[:80].replace("\n", " ")
            print(f"  {chr(10003)} [{name}] done. {preview}", flush=True)

    async def start_listening(self) -> None:
        """Read messages from stdin

        Prefer prompt_toolkit (line editing/history/arrow keys + command completion + multiline), fallback to input() on failure
        """
        self._running = True
        self._status = AdapterStatus.RUNNING
        logger.info("CLI adapter started listening")

        # Router is now ready; construct command completer and initialize PromptSession
        completer = None
        auto_suggest = None
        try:
            from arh.gateway.cli.completer import CommandCompleter, CommandAutoSuggest
            if self._command_provider is not None:
                completer = CommandCompleter(
                    commands_provider=self._command_provider,
                    skill_provider=self._skill_provider,
                )
                auto_suggest = CommandAutoSuggest(
                    commands_provider=self._command_provider,
                )
        except Exception as e:
            logger.debug(f"Completer construction failed (does not affect input): {e}")

        self._prompt_session = _try_load_prompt_session(
            completer=completer,
            auto_suggest=auto_suggest,
            multiline=True,
        )
        if self._prompt_session is not None:
            logger.info("CLI input enabled with prompt_toolkit (multiline + completion + history)")
        else:
            logger.info("CLI input falling back to bare input() (no line editing)")

        # Startup complete, print welcome screen (all init logs are done)
        self._print_welcome()
        # Async wait for first provider health check result (max 2s) to show status line
        try:
            await asyncio.sleep(0.5)  # Give probe_all some time
            self._print_status_line()
        except Exception:
            pass

        loop = asyncio.get_event_loop()
        import shutil as _shutil
        import sys as _sys

        def _print_separator():
            """Print a dim full-width horizontal line above the input box.

            Uses shutil.get_terminal_size() so the width is re-read on every
            call (handles terminal resize). Writes directly to stdout with
            an ANSI dim escape — no Rich involvement, no caching surprises.
            """
            try:
                cols = _shutil.get_terminal_size(fallback=(80, 24)).columns
            except Exception:
                cols = 80
            line = "─" * max(cols, 20)
            _sys.stdout.write(f"\033[2m{line}\033[0m\n")
            _sys.stdout.flush()

        while self._running:
            try:
                # Top separator before the input box.
                # The BOTTOM rule is drawn by prompt_toolkit's bottom_toolbar
                # while the input is active — see _try_load_prompt_session().
                _print_separator()

                # Prefer prompt_toolkit
                if self._prompt_session is not None:
                    line = await self._prompt_session.prompt_async("❯ ")
                    line = (line or "").strip()
                else:
                    # Degradation path: bare input — print bottom rule manually.
                    line = await loop.run_in_executor(None, lambda: input("❯ ").strip())
                    _print_separator()

                if not line:
                    continue
                if line in ("/quit", "/exit"):
                    logger.info("Exiting CLI mode")
                    await self._reflect_session_on_quit()
                    self._running = False
                    break

                message = self.normalize_message({
                    "user_id": "cli_user",
                    "chat_id": self._cli_chat_id,
                    "content": line,
                    "message_id": str(id(line)),
                    "is_group": False,
                    "timestamp": loop.time(),
                })

                # Prefer streaming callback
                if self.stream_callback is not None:
                    try:
                        async for ev in self.stream_callback(message):
                            await self.render_stream_event(ev)
                    except Exception as e:
                        logger.error(f"Stream processing exception: {e}", exc_info=True)
                        print(f"\n{chr(10060)} Processing exception: {e}\n")

                    # Consume /queue: auto-dispatch queued messages sequentially
                    await self._drain_queue()
                elif self.message_callback:
                    reply = await self.message_callback(message)
                    if reply:
                        print(f"\n{reply}\n")

            except (EOFError, KeyboardInterrupt):
                await self._reflect_session_on_quit()
                self._running = False
                break

    async def _reflect_session_on_quit(self) -> None:
        """Perform L2 reflection (generate session summary) when user exits CLI

        Only triggers when the current session had at least one valid conversation.
        This operation may take 3-10s waiting for LLM, so a progress indicator is shown.
        """
        last_session = getattr(self, "_last_session", None)
        if last_session is None:
            return
        try:
            from arh.runtime.current import get_current_runtime
            runtime = get_current_runtime()
            if runtime is None:
                # No runtime context (should not happen under normal circumstances)
                # Try to get from global scope
                from arh.runtime.session_reflector import get_reflector
                reflector = get_reflector()
                # No-provider mode: only record stats, no summary generation
                await reflector.on_session_end(
                    session_id=last_session.session_id,
                    user_id=getattr(last_session, "user_id", "_default"),
                    channel=getattr(last_session, "channel", "unknown"),
                    messages=[],
                    provider=None,
                )
                return

            print(f"\n{chr(128221)} Summarizing this session (will save to data/memory/sessions/, available for continuation on next conversation)...", flush=True)
            summary = await runtime.reflect_and_close_session(last_session)
            if summary and summary.raw_markdown:
                # Brief feedback
                if summary.has_unfinished_work:
                    print(f"   {chr(10003)} Recorded {len(summary.remaining)} unfinished items, will remind you next time", flush=True)
                else:
                    print(f"   {chr(10003)} Session summary saved", flush=True)
        except Exception as e:
            logger.debug(f"_reflect_session_on_quit failed (ignoring): {e}")

    async def stop_listening(self) -> None:
        self._running = False
        logger.info("CLI adapter stopped listening")

    async def _drain_queue(self) -> None:
        """Consume /queue: each queued prompt is automatically dispatched as a new round"""
        try:
            from arh.runtime.interaction_buffer import pop_queued
        except ImportError:
            return
        last_session = getattr(self, "_last_session", None)
        if last_session is None:
            return
        loop = asyncio.get_event_loop()
        while True:
            queued = pop_queued(last_session.session_id)
            if queued is None:
                break
            print(f"\n{chr(128459)} Auto-consuming queued message: {queued[:80]}...", flush=True)
            msg = self.normalize_message({
                "user_id": "cli_user",
                "chat_id": self._cli_chat_id,
                "content": queued,
                "message_id": str(id(queued)),
                "is_group": False,
                "timestamp": loop.time(),
            })
            if self.stream_callback is not None:
                try:
                    async for ev in self.stream_callback(msg):
                        await self.render_stream_event(ev)
                except Exception as e:
                    logger.error(f"queue dispatch exception: {e}", exc_info=True)
                    break

    async def send_message(self, chat_id: str, content: str, **kwargs) -> None:
        print(f"\n{content}\n")

    async def send_formatted(self, chat_id: str, content: str, format: str = "markdown") -> None:
        """CLI direct output (terminal supports Markdown rendering via rich, etc.)"""
        print(f"\n{content}\n")

    async def send_streaming_start(self, chat_id: str) -> str:
        print("\n", end="", flush=True)
        return "cli_stream"

    async def send_streaming_chunk(self, chat_id: str, message_id: str, chunk: str) -> None:
        print(chunk, end="", flush=True)

    async def send_streaming_end(self, chat_id: str, message_id: str, full_text: str) -> None:
        print("\n")


# ---- ApprovalGate CLI implementation ----

async def cli_approval_callback(req):
    """Terminal interactive approval callback with numbered options (Claude Code style)

    Uses numbered options with keyboard navigation:
    1. Allow once
    2. Allow always (if supported)
    3. Deny

    Returns: One of the ApprovalDecision enums
    - ALLOW_ONCE:   Allow this time only.
    - ALLOW_ALWAYS: Allow and add rule (subsequent identical commands won't ask)
    - DENY:         Deny
    """
    from arh.runtime.approval import ApprovalDecision
    from arh.ui.theme import COLORS
    from arh.ui.icons import ICON
    from rich.console import Console
    from rich.panel import Panel
    from rich.text import Text
    from prompt_toolkit import PromptSession
    from prompt_toolkit.key_binding import KeyBindings

    console = Console()

    # Build styled content (Claude Code style)
    content = Text()
    content.append(f"{ICON.TOOL} ", style="arh.tool_name")
    content.append(f"Permission Required\n", style="arh.panel_title")
    content.append(f"  Operation: {req.operation}\n", style="arh.text")
    content.append(f"  Risk Level: {req.risk_level}\n\n", style="arh.warn")
    content.append(f"  {req.description[:200]}", style="arh.muted")

    if req.payload:
        content.append("\n")
        for k, v in req.payload.items():
            sval = str(v)
            if len(sval) > 200:
                sval = sval[:200] + "..."
            content.append(f"\n  {k}: {sval}", style="arh.tool_arg_key")

    # Display themed panel (Claude Code style)
    panel = Panel(
        content,
        title=f"[arh.panel_title]{ICON.TOOL} Permission Required[/]",
        title_align="left",
        border_style=COLORS["info"],
        padding=(0, 1),
    )
    console.print(panel)

    # Build numbered options (Claude Code style)
    allow_always_supported = getattr(req, "allow_always_supported", True)

    console.print()  # Empty line for spacing

    # Option 1: Allow once
    opt1 = Text()
    opt1.append("  1. ", style="arh.success")
    opt1.append("Allow once", style="arh.text")
    console.print(opt1)

    # Option 2: Allow always (if supported)
    if allow_always_supported:
        opt2 = Text()
        opt2.append("  2. ", style="arh.info")
        opt2.append("Allow always (add to rules)", style="arh.text")
        console.print(opt2)

    # Option 3: Deny
    opt3 = Text()
    opt3.append("  3. ", style="arh.error")
    opt3.append("Deny", style="arh.text")
    console.print(opt3)

    console.print()  # Empty line for spacing

    # Use prompt_toolkit with key bindings for 1, 2, 3
    decision = None

    try:
        # Create key bindings to capture 1, 2, 3 directly
        kb = KeyBindings()

        @kb.add("1")
        def _opt1(event):
            event.app.exit(result=ApprovalDecision.ALLOW_ONCE)

        if allow_always_supported:
            @kb.add("2")
            def _opt2(event):
                event.app.exit(result=ApprovalDecision.ALLOW_ALWAYS)

            @kb.add("3")
            def _opt3(event):
                event.app.exit(result=ApprovalDecision.DENY)
        else:
            @kb.add("2")
            def _opt2(event):
                event.app.exit(result=ApprovalDecision.DENY)

        # Also support up/down arrow for navigation (visual feedback only)
        # The actual selection is done via 1, 2, 3 keys

        session = PromptSession(key_bindings=kb, multiline=False)
        decision = await session.prompt_async("Choice (1/2/3): ")

    except ImportError:
        # Fallback to simple input
        loop = asyncio.get_event_loop()
        ans = await loop.run_in_executor(
            None, lambda: input("Choice (1/2/3): ").strip()
        )
        if ans == "1":
            decision = ApprovalDecision.ALLOW_ONCE
        elif ans == "2" and allow_always_supported:
            decision = ApprovalDecision.ALLOW_ALWAYS
        else:
            decision = ApprovalDecision.DENY
    except (EOFError, KeyboardInterrupt):
        console.print("  [arh.error]Cancelled[/]")
        return ApprovalDecision.DENY

    # Process decision and clear prompt
    if decision == ApprovalDecision.ALLOW_ALWAYS:
        console.print("  [arh.info]✓ Allowed (and added to rules)[/]")
        # Clear the panel (move cursor up and clear)
        console.print("\033[F" * 10, end="")  # Move up to clear
        return decision
    if decision == ApprovalDecision.ALLOW_ONCE:
        console.print("  [arh.success]✓ Allowed (this time only)[/]")
        console.print("\033[F" * 10, end="")  # Move up to clear
        return decision

    console.print("  [arh.error]✗ Denied[/]")
    console.print("\033[F" * 10, end="")  # Move up to clear
    return ApprovalDecision.DENY
async def cli_skill_approval_callback(extracted_skill) -> bool:
    """Terminal interactive Skill extraction approval callback with numbered options

    Uses numbered options with keyboard navigation:
    1. Save
    2. Skip

    Args:
        extracted_skill: ExtractedSkill instance

    Returns:
        True=user confirmed save, False=rejected
    """
    from prompt_toolkit import PromptSession
    from prompt_toolkit.key_binding import KeyBindings

    border = chr(9472) * 60
    print()
    print(f"{chr(9484)}{border}")
    print(f"| [Skill Extraction Suggestion]")
    print(f"| Name: {extracted_skill.name}")
    desc = extracted_skill.description or "(no description)"
    if len(desc) > 100:
        desc = desc[:100] + "..."
    print(f"| Description: {desc}")
    print(f"| This task looks reusable. Save as a Skill?")
    print(f"{chr(9492)}{border}")

    # Build numbered options
    print()
    print("  1. Save")
    print("  2. Skip")
    print()

    decision = None

    try:
        # Create key bindings to capture 1, 2 directly
        kb = KeyBindings()

        @kb.add("1")
        def _opt1(event):
            event.app.exit(result=True)

        @kb.add("2")
        def _opt2(event):
            event.app.exit(result=False)

        session = PromptSession(key_bindings=kb, multiline=False)
        decision = await session.prompt_async("Choice (1/2): ")

    except ImportError:
        # Fallback to simple input
        loop = asyncio.get_event_loop()
        ans = await loop.run_in_executor(
            None, lambda: input("Choice (1/2): ").strip()
        )
        decision = ans == "1"
    except (EOFError, KeyboardInterrupt):
        print("(Skipped)")
        return False

    # Process decision and clear prompt
    if decision:
        print(f"  -> Saved skill '{extracted_skill.name}'")
        print("\033[F" * 8, end="")  # Move up to clear
        return True
    print("  -> Skipped")
    print("\033[F" * 8, end="")  # Move up to clear
    return False
