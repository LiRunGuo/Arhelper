"""
CLI 命令自动补全 + 内联建议（参考 hermes-agent SlashCommandCompleter）

提供两个能力：
1. CommandCompleter（Tab/上下键弹出菜单）：用户输入 /m → 候选 /mode、/memory…
2. CommandAutoSuggest（灰色 ghost text 实时建议）：输入 /us → 行尾灰色显示 "age"

两者共用同一份命令清单，启动时从 router._command_handlers 拉取。
"""

from __future__ import annotations

from typing import Callable, Dict, Iterable, Mapping, Optional

try:
    from prompt_toolkit.auto_suggest import AutoSuggest, Suggestion
    from prompt_toolkit.completion import Completer, Completion
    _PT_AVAILABLE = True
except ImportError:
    _PT_AVAILABLE = False
    AutoSuggest = object       # type: ignore[assignment,misc]
    Completer = object         # type: ignore[assignment,misc]
    Completion = object        # type: ignore[assignment,misc]
    Suggestion = object        # type: ignore[assignment,misc]


# 命令短描述（供补全菜单 display_meta 显示）
DEFAULT_COMMAND_DESCRIPTIONS: Dict[str, str] = {
    "/help":          "列出所有命令",
    "/quit":          "退出 CLI",
    "/exit":          "退出 CLI",
    # Session
    "/new":           "开新会话",
    "/reset":         "同 /new",
    "/clear":         "清屏 + 新会话",
    "/history":       "显示对话历史",
    "/save":          "保存对话为 markdown",
    "/retry":         "重发上一轮",
    "/undo":          "撤回最后一对消息",
    "/title":         "重命名当前 conversation",
    "/branch":        "分支会话",
    "/fork":          "同 /branch",
    "/compress":      "手动压缩对话",
    "/snap":          "快照",
    "/snapshot":      "快照",
    "/stop":          "中止当前 turn",
    "/background":    "后台执行",
    "/bg":            "同 /background",
    "/btw":           "旁支问题（不进 history）",
    "/agents":        "活跃任务",
    "/tasks":         "活跃任务",
    "/queue":         "排队下一轮",
    "/q":             "同 /queue",
    "/steer":         "工具边界注入",
    "/status":        "会话详情",
    "/resume":        "从 checkpoint 恢复",
    # Info
    "/profile":       "显示 profile / ARH_HOME",
    "/usage":         "本会话 token 统计",
    "/insights":      "跨会话累计统计",
    "/platforms":     "通道状态",
    "/gateway":       "同 /platforms",
    "/copy":          "复制最后一条回复",
    "/debug":         "调试报告",
    # Configuration
    "/config":        "查看当前配置",
    "/model":         "切换 LLM 模型",
    "/provider":      "同 /model",
    "/personality":   "切换人格",
    "/verbose":       "切换工具详细度",
    "/yolo":          "YOLO 模式",
    "/mode":          "权限模式 default/plan/edits/yolo",
    "/allow-rules":   "命令审批记忆",
    "/llm":           "LLM 配置",
    # Tools & Skills
    "/tools":         "列出工具",
    "/toolsets":      "同 /tools",
    "/skills":        "列出 skill",
    "/cron":          "定时任务",
    "/reload":        "重载 .env",
    "/plugins":       "列出插件",
    "/checkpoints":   "checkpoint 列表",
    "/env":           "环境信息",
}


class CommandCompleter(Completer):
    """Slash 命令 + 子命令补全（菜单式）

    用法：
        completer = CommandCompleter(commands_provider=lambda: list(router._command_handlers))
        PromptSession(completer=completer, complete_while_typing=True)
    """

    def __init__(
        self,
        commands_provider: Callable[[], Iterable[str]],
        descriptions: Optional[Mapping[str, str]] = None,
        skill_provider: Optional[Callable[[], Iterable[str]]] = None,
    ):
        """
        Args:
            commands_provider: 返回当前注册命令列表的函数（每次补全调一次，支持动态命令）
            descriptions: 命令名 → 描述 的映射
            skill_provider: 可选，返回 learned skill 名字的函数（用于 /<skill-name>）
        """
        self._commands_provider = commands_provider
        self._descriptions = dict(descriptions or DEFAULT_COMMAND_DESCRIPTIONS)
        self._skill_provider = skill_provider

    def get_completions(self, document, complete_event):
        if not _PT_AVAILABLE:
            return
        text = document.text_before_cursor
        if not text.startswith("/"):
            return

        # 已经输入了空格 → 走子命令补全
        if " " in text:
            yield from self._get_subcommand_completions(document, text)
            return

        word = text[1:].lower()  # 去掉 "/"
        try:
            cmds = list(self._commands_provider() or [])
        except Exception:
            cmds = []

        seen = set()
        # 内置命令
        for cmd in sorted(cmds):
            if not cmd.startswith("/"):
                continue
            cmd_name = cmd[1:].lower()
            if cmd_name.startswith(word) and cmd not in seen:
                seen.add(cmd)
                desc = self._descriptions.get(cmd, "")
                # 用户已经输入了完整命令时，加空格让 menu 不消失
                replace = cmd_name + " " if cmd_name == word else cmd_name
                yield Completion(
                    replace,
                    start_position=-len(word),
                    display=cmd,
                    display_meta=desc,
                )

        # /quit 是 CLI adapter 自处理的，不在 router 中
        if "/quit" not in seen and "quit".startswith(word):
            yield Completion(
                "quit ",
                start_position=-len(word),
                display="/quit",
                display_meta="退出 CLI",
            )

        # learned skills（/<skill-name>）
        if self._skill_provider is not None:
            try:
                for skill_name in self._skill_provider() or []:
                    cmd = "/" + skill_name
                    if cmd in seen:
                        continue
                    sn_lower = skill_name.lower()
                    if sn_lower.startswith(word):
                        yield Completion(
                            sn_lower,
                            start_position=-len(word),
                            display=cmd,
                            display_meta="🧠 learned skill",
                        )
            except Exception:
                pass

    def _get_subcommand_completions(self, document, text: str):
        """子命令 / 参数补全

        目前支持：
        - /model <prefix>         → OpenRouter 模型目录 fuzzy 补全
        - /model list <prefix>    → provider 补全
        - /model search <key>     → 自由输入
        """
        # 拆分：head 是 "/model"，rest 是光标前已输入的参数串
        head, _, rest = text.partition(" ")
        head = head.lower()

        if head in ("/model", "/provider"):
            yield from self._complete_model_arg(rest)
            return

    def _complete_model_arg(self, rest: str):
        """补全 /model 后面的参数。

        用户输入示意：
            /model ki|                → 补 kimi-k2.6 等
            /model moonshotai/|       → 补所有 moonshotai/* 模型
            /model list m|            → 补 provider（moonshotai / meta / minimax...）
        """
        # 拆子命令
        parts = rest.split()
        sub_is_list = (len(parts) >= 1 and parts[0].lower() in ("list", "ls"))
        # 当前正在补的 word（可能是空字符串 = 用户刚敲完 空格）
        word = parts[-1] if (parts and not rest.endswith(" ")) else ""

        try:
            from arh.llm.openrouter_catalog import (
                search_models, list_providers,
            )
        except Exception:
            return

        # /model list <provider>
        if sub_is_list and (len(parts) == 2 or (len(parts) == 1 and rest.endswith(" "))):
            try:
                provs = list_providers()
            except Exception:
                provs = []
            wl = word.lower()
            for p in provs:
                if not wl or p.startswith(wl):
                    yield Completion(
                        p,
                        start_position=-len(word),
                        display=p,
                        display_meta="provider",
                    )
            return

        # /model <model-id>
        # （不在 list/search/refresh 子命令模式下就走模型 id 补全）
        if parts and parts[0].lower() in ("list", "ls", "search", "refresh", "show"):
            return  # 子命令后面不做模型补全（除了上面 list 的 provider）

        wl = word.lower().strip()
        # 避免每次都拉全 369 个候选 —— 空 word 时最多返回 15 个热门
        try:
            picks = search_models(
                wl, limit=15 if wl else 10, only_tools=True,
            )
        except Exception:
            picks = []

        # 排序：精确/前缀匹配优先
        def _score(m):
            lid = m.id.lower()
            lshort = m.short_name.lower()
            if not wl:
                return 0
            if lid == wl or lshort == wl:
                return 0
            if lid.startswith(wl) or lshort.startswith(wl):
                return 1
            return 2
        picks.sort(key=_score)

        for m in picks:
            ctx_k = (
                f"{m.context_length // 1000}K"
                if m.context_length else "?"
            )
            meta = f"ctx={ctx_k} · {m.format_cost()}"
            yield Completion(
                m.id,
                start_position=-len(word),
                display=m.id,
                display_meta=meta,
            )


class CommandAutoSuggest(AutoSuggest):
    """灰色 ghost text 实时建议

    用户输入 /us → 行尾灰色显示 "age"
    Right Arrow / Ctrl+E 接受建议
    """

    def __init__(
        self,
        commands_provider: Callable[[], Iterable[str]],
        history_suggest: Optional[AutoSuggest] = None,
    ):
        self._commands_provider = commands_provider
        self._history = history_suggest

    def get_suggestion(self, buffer, document):
        if not _PT_AVAILABLE:
            return None
        text = document.text_before_cursor

        # 非斜杠命令：交给 history 兜底
        if not text.startswith("/"):
            if self._history is not None:
                return self._history.get_suggestion(buffer, document)
            return None

        # 已经输入了空格：不建议
        if " " in text:
            return None

        word = text[1:].lower()
        if not word:
            return None

        try:
            cmds = sorted(self._commands_provider() or [])
        except Exception:
            cmds = []

        # 命令补全到完整名
        for cmd in cmds:
            if not cmd.startswith("/"):
                continue
            cmd_name = cmd[1:].lower()
            if cmd_name.startswith(word) and cmd_name != word:
                return Suggestion(cmd_name[len(word):])

        # /quit
        if "quit".startswith(word) and word != "quit":
            return Suggestion("quit"[len(word):])

        return None
