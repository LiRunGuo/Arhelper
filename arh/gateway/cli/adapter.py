"""
CLI 交互适配器

提供命令行交互方式，作为最基础的消息通道。
同时提供 ApprovalGate 的 CLI 实现：危险/非白名单命令在终端弹出 [y/N] 确认。

输入栈：
- 优先用 prompt_toolkit（支持行编辑、命令历史、上下方向键、Ctrl+A/E/W/U）
- 不可用时降级到 input()（兼容性兜底，无行编辑）

参考 OpenHarness 的 InputSession 设计。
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


# 历史文件位置（优先 ARH_HOME/.cli_history，回退 ~/.arh_cli_history）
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
    """尝试构建 prompt_toolkit 的 PromptSession，失败返回 None

    Args:
        history_path: 命令历史文件
        completer: CommandCompleter 实例（菜单补全）
        auto_suggest: CommandAutoSuggest 实例（灰色 ghost text）
        multiline: 是否启用多行模式
            - True：Enter 直接提交；Alt+Enter / Esc+Enter / Ctrl+J 才换行
              （Hermes/Claude Code/大多数 CLI 默认行为，符合直觉）
            - False：纯单行模式（连换行都不允许）
    """
    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.history import FileHistory
        from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
        from prompt_toolkit.styles import Style
        from prompt_toolkit.key_binding import KeyBindings

        Path(history_path).parent.mkdir(parents=True, exist_ok=True)

        style = Style.from_dict({
            "prompt": "ansicyan bold",
            "auto-suggestion": "fg:#888888 italic",
        })

        # 默认 history-based AutoSuggest 兜底
        history_suggest = AutoSuggestFromHistory()
        if auto_suggest is None:
            auto_suggest = history_suggest

        # 智能 Enter 行为（多行模式 + 默认 Enter 提交）：
        # - Enter            → 提交（符合直觉）
        # - Alt+Enter        → 换行（多行模式）
        # - Esc, Enter       → 换行（兼容 vim 用户）
        # - Ctrl+J           → 换行（POSIX terminal 标准）
        # - Ctrl+D 空行       → EOF 退出
        kb = None
        if multiline:
            kb = KeyBindings()

            @kb.add("enter")
            def _enter(event):
                """Enter 直接提交，无论多行模式与否"""
                event.current_buffer.validate_and_handle()

            @kb.add("escape", "enter")
            def _esc_enter(event):
                """Esc+Enter 在多行模式下换行（兼容 vim 用户预期）"""
                event.current_buffer.insert_text("\n")

            # Alt+Enter 在大多数终端等价于 ESC+Enter，prompt_toolkit 自动识别
            # Ctrl+J 是 LF (\n)，prompt_toolkit 默认会插入换行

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
        )
        return session
    except ImportError:
        logger.warning("prompt_toolkit 未安装，CLI 输入将退化到裸 input()。建议: pip install prompt_toolkit")
        return None
    except Exception as e:
        logger.warning(f"prompt_toolkit 初始化失败 ({e})，降级到 input()")
        return None


class CLIAdapter(BaseAdapter, OutboundMixin, StreamingMixin, MessageNormalizeMixin):
    """命令行交互适配器

    实现了 OutboundMixin 和 StreamingMixin，
    支持 Markdown 格式输出和流式显示。

    审批支持：通过 cli_approval_callback() 让 ApprovalGate 在终端弹出确认。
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
        logger.info("CLI 适配器初始化完成")

        # 命令补全 provider（延迟绑定 —— gateway 在 register_stream_callback 时注入）
        self._command_provider = None  # Optional[Callable[[], Iterable[str]]]
        self._skill_provider = None    # Optional[Callable[[], Iterable[str]]]

        # 行编辑/历史/补全 — 优先 prompt_toolkit
        # 注意：PromptSession 在 start_listening 创建（此时 router 已就绪可拿命令列表）
        self._prompt_session = None

        # 每次 CLI 启动生成一个独立的 chat_id，避免历史 session 状态泄漏到新会话
        # （旧实现写死 "cli_session" → session_id 永远是 cli:cli_user:cli_session
        # → 跨次启动共享所有任务/对话/记忆 → 严重的"幻觉式假完成"诱因）
        # 学 hermes-agent: timestamp + 6 char uuid（人可读 + 机器唯一）
        # 支持 ARH_RESUME_SESSION 环境变量 / --resume CLI 参数显式恢复旧 session
        import os as _os
        import uuid as _uuid
        from datetime import datetime as _dt
        resume = (_os.environ.get("ARH_RESUME_SESSION") or "").strip()
        if resume:
            self._cli_chat_id = resume
            self._cli_resumed = True
            logger.info(f"[CLI] 恢复旧会话 chat_id={resume}")
        else:
            self._cli_chat_id = (
                _dt.now().strftime("%Y%m%d_%H%M%S")
                + "_"
                + _uuid.uuid4().hex[:6]
            )
            self._cli_resumed = False
            logger.info(f"[CLI] 新会话 chat_id={self._cli_chat_id}")

        # 初始化 Rich 渲染器
        try:
            from arh.ui.renderer import StreamRenderer
            from arh.ui.console import get_console
            self._stream_renderer = StreamRenderer(console=get_console(), show_llm_turns=True)
            logger.info("CLI 输出已启用 Rich 渲染（Lobster 主题）")
        except Exception as e:
            self._stream_renderer = None
            logger.warning(f"Rich 渲染器初始化失败，将降级到纯 print: {e}")

        # 欢迎屏延迟到 start_listening() 启动时打印，避免与 gateway 启动日志交错

        # 注意：不再订阅 event_bus.tool_call.* —— 已由 StreamRenderer 通过
        # StreamEvent 统一渲染，避免一条工具调用被打印两次。

    def set_command_provider(self, provider) -> None:
        """注入命令列表 provider（gateway 调用，用于自动补全）"""
        self._command_provider = provider

    def set_skill_provider(self, provider) -> None:
        """注入 skill 列表 provider（用于补全 /<skill-name>）"""
        self._skill_provider = provider

    def _print_welcome(self) -> None:
        """打印美观的欢迎屏（参考 hermes-agent 启动屏：Logo + Tools + Skills + 配置）"""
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

            # -- 2) 当前配置信息（logo 右侧） --
            # 用真实 chat_id（即 init() 里生成的 timestamp+uuid），
            # 不要用 datetime.now() 假数据 —— 否则用户看到的 Session 标签
            # 跟 task_store / conversation 实际记录的 session_id 完全脱钩。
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
                cwd_short = "…" + cwd_short[-49:]
            info.append(f"   📂 {cwd_short}\n", style=COLORS["dim"])
            info.append(f"   🔖 Session: {sess_label}", style=COLORS["dim"])

            # -- 3) Tools 清单（按注册表） --
            try:
                from arh.tools.registry import tool_registry
                # 确保已 auto_discover
                if not tool_registry.list_tools():
                    tool_registry.auto_discover()
                tool_names = sorted(tool_registry.list_tools())
            except Exception:
                tool_names = []

            tools_text = Text()
            tools_text.append("Available Tools\n", style=f"bold {COLORS['text_bright']}")
            # 分行显示，每行 3-4 个
            if tool_names:
                chunks = []
                for i in range(0, len(tool_names), 3):
                    chunks.append("  ".join(tool_names[i:i+3]))
                for chunk in chunks[:6]:
                    tools_text.append(f"  {chunk}\n", style=COLORS["muted"])
                remaining = len(tool_names) - 6 * 3
                if remaining > 0:
                    tools_text.append(f"  (... {remaining} more tools)\n", style=COLORS["dim"])

            # -- 4) Skills 清单（按 name 分组或全列出） --
            try:
                from arh.skills.loader import skill_loader
                skill_names = sorted(skill_loader.list_skills())
            except Exception:
                skill_names = []

            skills_text = Text()
            skills_text.append("\nAvailable Skills\n", style=f"bold {COLORS['text_bright']}")
            # 按类别简单分组
            categories = {
                "research": ["arxiv", "topic_research", "trend_analysis",
                             "paper_deep_dive", "daily_digest"],
                "software": ["writing_plans", "systematic_debugging",
                             "test_driven_development", "github_code_review",
                             "codebase_inspection"],
                "documents": ["ocr_documents"],
                "learned 🧠": [],
            }
            # 判断每个 skill 归入哪个分类 + learned
            for name in skill_names:
                skill = skill_loader.get(name)
                if skill and "learned" in (getattr(skill, "file_path", "") or ""):
                    categories["learned 🧠"].append(name)

            for cat, items in categories.items():
                items_in = [n for n in items if n in skill_names or "learned" in cat]
                if not items_in:
                    continue
                # 类别标题独占一行；每个 skill 缩进对齐独占一行，避免长行
                # 在窄终端被自动折断到 Panel 之外（welcome 截图问题）。
                skills_text.append(f"  {cat}\n", style=COLORS["info"])
                # 同类最多展示 8 个，超出折叠 (+N)
                shown = items_in[:8]
                for n in shown:
                    skills_text.append(f"    • {n}\n", style=COLORS["muted"])
                if len(items_in) > len(shown):
                    skills_text.append(
                        f"    +{len(items_in) - len(shown)} more…\n",
                        style=COLORS["dim"],
                    )

            # -- 5) Tips 随机一句 --
            tips = [
                "按 `/arxiv <关键词>` 直接搜论文",
                "按 `/help` 看所有命令",
                "按 `/mode plan` 进入 Plan 模式（写入工具会被拦截）",
                "按 `a` 让同类 exec 命令永久免审批",
                "按 `Alt+Enter` 输入换行（多行 prompt）",
                "任务完成后会自动提炼 skill 到 arh/skills/learned/",
                "按 `/usage` 查看本会话成本",
                "按 `/queue <prompt>` 排队下一轮",
            ]
            tip_text = Text()
            tip_text.append("\n✦ ", style=COLORS["primary"])
            tip_text.append("Tip: ", style=f"bold {COLORS['text_bright']}")
            tip_text.append(random.choice(tips), style=COLORS["muted"])

            # -- 6) 统计行 --
            stat = Text()
            stat.append("\n")
            stat.append(f"{len(tool_names)} tools", style=COLORS["info"])
            stat.append(" · ", style=COLORS["dim"])
            stat.append(f"{len(skill_names)} skills", style=COLORS["info"])
            stat.append(" · ", style=COLORS["dim"])
            stat.append("/help ", style=COLORS["primary"])
            stat.append("for commands", style=COLORS["dim"])

            # -- 7) 组装 Panel --
            # 左：logo + info，右：tools + skills
            left = Text.assemble(logo, info)
            right = Text.assemble(tools_text, skills_text)

            # 用 Table 实现二栏；右列 overflow=fold 防止长行被截到 Panel 外
            tbl = Table.grid(padding=(0, 2), expand=True)
            tbl.add_column(width=34, no_wrap=False, overflow="fold")
            tbl.add_column(no_wrap=False, overflow="fold", ratio=1)
            tbl.add_row(left, right)

            import importlib
            try:
                arh_version = importlib.import_module("arh").__version__  # 若有
            except Exception:
                arh_version = "0.1.0"

            c.print(Panel(
                Group(tbl, stat),
                border_style=COLORS['primary'],
                padding=(0, 1),
                title=f"[{COLORS['primary']}]ARH v{arh_version} · AI Research Helper[/]",
                title_align="center",
            ))
            c.print(tip_text)
        except Exception as e:
            logger.debug(f"欢迎屏渲染失败: {e}")

    def _print_status_line(self) -> None:
        """打印一行简短的就绪状态（模仿 claude-code：Model · Provider · Ready）"""
        try:
            from arh.ui.console import get_console
            from arh.ui.icons import ICON
            from arh.ui.theme import COLORS
            from arh.core.config import get_config
            from rich.text import Text

            cfg = get_config()
            model = getattr(cfg.llm, "model", "") or "-"
            provider = getattr(cfg.llm, "provider", "") or "-"

            # 读取 provider 健康状态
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
            line.append("  ·  ", style=COLORS["dim"])
            line.append(provider, style=COLORS["info"])
            line.append("  ·  ", style=COLORS["dim"])
            line.append(model, style=COLORS["muted"])
            line.append("  ·  ", style=COLORS["dim"])
            line.append("日志→ logs/arh.log", style=COLORS["dim"])

            c = get_console()
            c.print(line)
            c.print()
        except Exception as e:
            logger.debug(f"状态行渲染失败: {e}")

    async def render_stream_event(self, event) -> None:
        """渲染 StreamEvent 到终端

        优先使用 Rich 渲染器（美观、主题化），不可用时降级到 print。
        单个 event 渲染失败时不中断整个 stream —— 这样一个事件出错
        不会导致后续所有事件都丢。
        """
        try:
            if getattr(self, "_stream_renderer", None) is not None:
                await self._stream_renderer.render(event)
            else:
                await self._fallback_render(event)
        except Exception as e:
            # 不让单个 event 的渲染错误打断整个 stream。
            # 注意：warning 会被控制台 handler 放行（默认级别 WARNING），
            # 所以这里只给一句简短摘要；完整 traceback 用 debug 级别
            # 仅写入 logs/arh.log（FileHandler），避免 traceback 直接刷到用户屏幕。
            logger.warning(
                f"渲染事件 {type(event).__name__} 失败（不影响后续）: {e}"
            )
            logger.debug(
                f"渲染事件 {type(event).__name__} 失败 traceback：",
                exc_info=True,
            )
            # 尝试 fallback
            try:
                await self._fallback_render(event)
            except Exception:
                pass

    async def _fallback_render(self, event) -> None:
        """降级渲染（不依赖 Rich）"""
        from arh.core.stream_events import (
            StreamStart, StreamEnd, TextComplete, TextDelta,
            LLMCallStart, LLMCallEnd,
            ToolCallStart, ToolCallProgress, ToolCallComplete, ToolCallError,
            PlanModeEnter, PlanModeExit, PlanGateBlocked,
            MemoryRecall, Compaction,
            TurnStart, TurnEnd, AbortEvent, ErrorEvent,
        )
        if isinstance(event, StreamStart):
            print(f"\n┌─ ARH 处理: {event.user_query[:60]}", flush=True)
        elif isinstance(event, TurnStart):
            print(f"│ ─── Turn {event.turn} ───", flush=True)
        elif isinstance(event, LLMCallStart):
            print(f"│ ⏺ LLM 思考中... (model={event.model}, msgs={event.message_count})", flush=True)
        elif isinstance(event, LLMCallEnd):
            note = "→ 调用工具" if event.has_tool_calls else "→ 文本回复"
            print(f"│ ⏹ LLM 完成 ({event.duration_ms}ms, {event.tokens} tokens) {note}", flush=True)
        elif isinstance(event, ToolCallStart):
            args_str = self._summarize_args(event.args)
            print(f"│   🔧 [{event.tool_name}] {args_str}", flush=True)
        elif isinstance(event, ToolCallProgress):
            print(f"│      ⏳ {event.chunk[:80]}", flush=True)
        elif isinstance(event, ToolCallComplete):
            print(f"│   ✅ [{event.tool_name}] done ({event.duration_ms}ms)", flush=True)
        elif isinstance(event, ToolCallError):
            print(f"│   ❌ [{event.tool_name}] failed [{event.error_category or '?'}]: {event.error[:80]}", flush=True)
        elif isinstance(event, PlanModeEnter):
            print(f"│ 📋 进入 Plan 模式: {event.reason}", flush=True)
        elif isinstance(event, PlanModeExit):
            print(f"│ ▶️  退出 Plan，开始执行: {event.plan_summary[:100]}", flush=True)
        elif isinstance(event, PlanGateBlocked):
            print(f"│ 🚫 工具 [{event.tool_name}] 被 Plan 拦截: {event.reason}", flush=True)
        elif isinstance(event, MemoryRecall):
            n = len(event.recalled_memories)
            print(f"│ 🧠 召回 {n} 条记忆: {event.query[:50]}", flush=True)
        elif isinstance(event, Compaction):
            print(f"│ 📦 上下文压缩: {event.tokens_before} → {event.tokens_after} tokens", flush=True)
        elif isinstance(event, TextComplete) and event.is_final:
            print(f"│\n└─ 最终回复:\n\n{event.text}\n", flush=True)
        elif isinstance(event, TextComplete) and getattr(event, "is_amendment", False):
            # 补充内容（artifact 摘要等）—— 不要重复整段 reply
            body = (event.text or "").strip()
            if body:
                print(f"\n── 补充 ──\n{body}\n", flush=True)
        elif isinstance(event, AbortEvent):
            print(f"│ ⛔ 已中止: {event.reason}", flush=True)
        elif isinstance(event, ErrorEvent):
            print(f"│ 🛑 错误 [{event.stage}]: {event.message}", flush=True)
        elif isinstance(event, StreamEnd):
            status = "✓" if event.success else "✗"
            print(f"   {status} 共 {event.total_turns} 轮 / {event.total_tool_calls} 次工具 / {event.total_tokens} tokens\n", flush=True)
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
        """工具调用开始时打印一行提示（兼容路径，event_bus 触发）"""
        name = data.get("name", "?")
        summary = data.get("summary", "") or ""
        args = data.get("args", {}) or {}
        arg_hint = ""
        for k in ("query", "topic", "command", "path", "url", "task", "action", "name", "subject"):
            if k in args and args[k]:
                v = str(args[k])
                arg_hint = f" {k}={v[:60]!r}" + ("..." if len(v) > 60 else "")
                break
        print(f"  ⚙ [{name}]{arg_hint}  ({summary})", flush=True)

    async def _on_tool_end(self, data: dict) -> None:
        name = data.get("name", "?")
        is_error = data.get("is_error", False)
        if is_error:
            cat = data.get("error_category", "")
            preview = data.get("output_preview", "")[:80]
            print(f"  ✗ [{name}] failed [{cat}]: {preview}", flush=True)
        else:
            preview = data.get("output_preview", "")[:80].replace("\n", " ")
            print(f"  ✓ [{name}] done. {preview}", flush=True)

    async def start_listening(self) -> None:
        """从标准输入读取消息

        优先使用 prompt_toolkit（行编辑/历史/上下键 + 命令补全 + 多行），失败时降级到 input()
        """
        self._running = True
        self._status = AdapterStatus.RUNNING
        logger.info("CLI 适配器开始监听")

        # 现在 router 已就绪，构造命令补全器并初始化 PromptSession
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
            logger.debug(f"补全器构造失败（不影响输入）: {e}")

        self._prompt_session = _try_load_prompt_session(
            completer=completer,
            auto_suggest=auto_suggest,
            multiline=True,
        )
        if self._prompt_session is not None:
            logger.info("CLI 输入已启用 prompt_toolkit（多行 + 补全 + 历史）")
        else:
            logger.info("CLI 输入回退到裸 input()（无行编辑）")

        # 启动完成，打印欢迎屏（此时所有初始化日志已经结束）
        self._print_welcome()
        # 异步等待第一次 provider 健康检查结果（最多 2s），用于显示状态行
        try:
            await asyncio.sleep(0.5)  # 给 probe_all 一点时间
            self._print_status_line()
        except Exception:
            pass

        loop = asyncio.get_event_loop()
        while self._running:
            try:
                # 优先 prompt_toolkit
                if self._prompt_session is not None:
                    line = await self._prompt_session.prompt_async("ARH> ")
                    line = (line or "").strip()
                else:
                    # 降级路径：bare input
                    line = await loop.run_in_executor(None, lambda: input("ARH> ").strip())

                if not line:
                    continue
                if line in ("/quit", "/exit"):
                    logger.info("退出 CLI 模式")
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

                # 优先使用流式回调
                if self.stream_callback is not None:
                    try:
                        async for ev in self.stream_callback(message):
                            await self.render_stream_event(ev)
                    except Exception as e:
                        logger.error(f"流式处理异常: {e}", exc_info=True)
                        print(f"\n❌ 处理异常: {e}\n")

                    # 消费 /queue 队列：把排队消息依次自动发起 dispatch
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
        """用户退出 CLI 时做 L2 反思（生成 session 总结）

        只有当本会话至少有一次有效对话时才触发。
        这个操作可能需要 3-10s 等待 LLM，所以会显示进度提示。
        """
        last_session = getattr(self, "_last_session", None)
        if last_session is None:
            return
        try:
            from arh.runtime.current import get_current_runtime
            runtime = get_current_runtime()
            if runtime is None:
                # 没有运行时上下文（正常情况下不该发生）
                # 尝试从全局拿
                from arh.runtime.session_reflector import get_reflector
                reflector = get_reflector()
                # 无 provider 模式：只记录 stats，不生成摘要
                await reflector.on_session_end(
                    session_id=last_session.session_id,
                    user_id=getattr(last_session, "user_id", "_default"),
                    channel=getattr(last_session, "channel", "unknown"),
                    messages=[],
                    provider=None,
                )
                return

            print("\n📝 正在总结本次会话（将保存到 data/memory/sessions/，下次对话可延续）...", flush=True)
            summary = await runtime.reflect_and_close_session(last_session)
            if summary and summary.raw_markdown:
                # 简短反馈
                if summary.has_unfinished_work:
                    print(f"   ✓ 已记下 {len(summary.remaining)} 条未完成工作，下次会提醒你", flush=True)
                else:
                    print("   ✓ 会话摘要已保存", flush=True)
        except Exception as e:
            logger.debug(f"_reflect_session_on_quit 失败（忽略）: {e}")

    async def stop_listening(self) -> None:
        self._running = False
        logger.info("CLI 适配器已停止监听")

    async def _drain_queue(self) -> None:
        """消费 /queue 队列：每条排队 prompt 当作新一轮 dispatch 自动发起"""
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
            print(f"\n📬 自动消费排队消息：{queued[:80]}...", flush=True)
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
                    logger.error(f"queue dispatch 异常: {e}", exc_info=True)
                    break

    async def send_message(self, chat_id: str, content: str, **kwargs) -> None:
        print(f"\n{content}\n")

    async def send_formatted(self, chat_id: str, content: str, format: str = "markdown") -> None:
        """CLI 直接输出（终端支持 Markdown 渲染由 rich 等处理）"""
        print(f"\n{content}\n")

    async def send_streaming_start(self, chat_id: str) -> str:
        print("\n", end="", flush=True)
        return "cli_stream"

    async def send_streaming_chunk(self, chat_id: str, message_id: str, chunk: str) -> None:
        print(chunk, end="", flush=True)

    async def send_streaming_end(self, chat_id: str, message_id: str, full_text: str) -> None:
        print("\n")


# ---- ApprovalGate 的 CLI 实现 ----

async def cli_approval_callback(req):
    """终端交互式审批回调（3 选项版）

    返回值：ApprovalDecision 枚举之一
    - ALLOW_ONCE:   本次允许
    - ALLOW_ALWAYS: 允许并加入规则（同类命令后续不再询问）
    - DENY:         拒绝

    用法（在 ARHApp.init 中注册）：
        from arh.gateway.cli.adapter import cli_approval_callback
        from arh.runtime import approval_gate
        approval_gate.set_approval_callback(cli_approval_callback)
    """
    from arh.runtime.approval import ApprovalDecision

    loop = asyncio.get_event_loop()

    border = "─" * 60
    print()
    print(f"┌{border}")
    print(f"│ [审批请求] operation={req.operation}  risk={req.risk_level}")
    print(f"│ {req.description}")
    if req.payload:
        for k, v in req.payload.items():
            sval = str(v)
            if len(sval) > 200:
                sval = sval[:200] + "..."
            print(f"│   {k}: {sval}")
    print(f"└{border}")

    # 构造选项提示
    allow_always_supported = getattr(req, "allow_always_supported", True)
    if allow_always_supported:
        hint = "[y] 允许一次   [a] 允许并记住同类   [n] 拒绝："
    else:
        hint = "[y] 允许   [n] 拒绝："

    try:
        # 优先用 prompt_toolkit（支持 Backspace/方向键）
        try:
            from prompt_toolkit import PromptSession
            session = PromptSession()
            ans_raw = await session.prompt_async(hint)
            ans = (ans_raw or "").strip().lower()
        except ImportError:
            ans = await loop.run_in_executor(
                None, lambda: input(hint).strip().lower()
            )
    except (EOFError, KeyboardInterrupt):
        print("(已取消)")
        return ApprovalDecision.DENY

    if ans in ("a", "always"):
        print("  → 已允许（并加入规则，同类命令后续不再询问）")
        return ApprovalDecision.ALLOW_ALWAYS
    if ans in ("y", "yes"):
        print("  → 已允许（仅本次）")
        return ApprovalDecision.ALLOW_ONCE
    print("  → 已拒绝")
    return ApprovalDecision.DENY


async def cli_skill_approval_callback(extracted_skill) -> bool:
    """终端交互式 Skill 提取审批回调

    在 CLI 中弹出确认提示，让用户决定是否保存自动提取的 Skill。

    Args:
        extracted_skill: ExtractedSkill 实例

    Returns:
        True=用户确认保存，False=拒绝
    """
    loop = asyncio.get_event_loop()

    border = "─" * 60
    print()
    print(f"┌{border}")
    print(f"│ [Skill 提取建议]")
    print(f"│ 名称: {extracted_skill.name}")
    desc = extracted_skill.description or "(无描述)"
    if len(desc) > 100:
        desc = desc[:100] + "..."
    print(f"│ 描述: {desc}")
    print(f"│ 这个任务看起来可以复用，是否保存为 Skill？")
    print(f"└{border}")

    hint = "[y] 保存   [n] 跳过："

    try:
        try:
            from prompt_toolkit import PromptSession
            session = PromptSession()
            ans_raw = await session.prompt_async(hint)
            ans = (ans_raw or "").strip().lower()
        except ImportError:
            ans = await loop.run_in_executor(
                None, lambda: input(hint).strip().lower()
            )
    except (EOFError, KeyboardInterrupt):
        print("(已跳过)")
        return False

    if ans in ("y", "yes"):
        print(f"  → 已保存 skill '{extracted_skill.name}'")
        return True
    print("  → 已跳过")
    return False

