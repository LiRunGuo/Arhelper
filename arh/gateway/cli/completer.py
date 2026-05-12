"""
CLI command自动补全 + 内联建议 (reference hermes-agent SlashCommandCompleter）

提供两个能力：
1. CommandCompleter（Tab/上下key弹出菜单）：用户input /m → 候选 /mode、/memory…
2. CommandAutoSuggest（灰色 ghost text 实时建议）：input /us → row尾灰色display "age"

两者共用同一份command清单，start时from router._command_handlers 拉取。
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


# command短description（供补全菜单 display_meta display）
DEFAULT_COMMAND_DESCRIPTIONS: Dict[str, str] = {
    "/help":          "column出所有command",
    "/quit":          "退出 CLI",
    "/exit":          "退出 CLI",
    # Session
    "/new":           "开新会话",
    "/reset":         "同 /new",
    "/clear":         "清屏 + 新会话",
    "/history":       "display对话历史",
    "/save":          "save对话为 markdown",
    "/retry":         "重发上一轮",
    "/undo":          "撤回最后一对消息",
    "/title":         "重命名when前 conversation",
    "/branch":        "分支会话",
    "/fork":          "同 /branch",
    "/compress":      "手动compress对话",
    "/snap":          "快照",
    "/snapshot":      "快照",
    "/stop":          "中止when前 turn",
    "/background":    "后台execute",
    "/bg":            "同 /background",
    "/btw":           "旁支问题（not进 history）",
    "/agents":        "活跃task",
    "/tasks":         "活跃task",
    "/queue":         "排队下一轮",
    "/q":             "同 /queue",
    "/steer":         "tool边界注入",
    "/status":        "会话详情",
    "/resume":        "from checkpoint resume",
    # Info
    "/profile":       "display profile / ARH_HOME",
    "/usage":         "本会话 token 统计",
    "/insights":      "跨会话累计统计",
    "/platforms":     "通道status",
    "/gateway":       "同 /platforms",
    "/copy":          "复制最后一条回复",
    "/debug":         "debug报告",
    # Configuration
    "/config":        "查看when前config",
    "/model":         "切换 LLM 模型",
    "/provider":      "同 /model",
    "/personality":   "切换人格",
    "/verbose":       "切换tool详细度",
    "/yolo":          "YOLO mode",
    "/mode":          "权限mode default/plan/edits/yolo",
    "/allow-rules":   "command审批记忆",
    "/llm":           "LLM config",
    # Tools & Skills
    "/tools":         "column出tool",
    "/toolsets":      "同 /tools",
    "/skills":        "column出 skill",
    "/cron":          "定时task",
    "/reload":        "重载 .env",
    "/plugins":       "column出插件",
    "/checkpoints":   "checkpoint columntable",
    "/env":           "环境info",
}


class CommandCompleter(Completer):
    """Slash command + 子command补全（菜单式）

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
            commands_provider: returnwhen前注册commandcolumntable'sfunction（每次补全调一次，supportdynamiccommand）
            descriptions: command名 → description 'smap
            skill_provider: optional，return learned skill 名字'sfunction（用于 /<skill-name>）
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

        # 已经inputNone格 → 走子command补全
        if " " in text:
            yield from self._get_subcommand_completions(document, text)
            return

        word = text[1:].lower()  # 去掉 "/"
        try:
            cmds = list(self._commands_provider() or [])
        except Exception:
            cmds = []

        seen = set()
        # 内置command
        for cmd in sorted(cmds):
            if not cmd.startswith("/"):
                continue
            cmd_name = cmd[1:].lower()
            if cmd_name.startswith(word) and cmd not in seen:
                seen.add(cmd)
                desc = self._descriptions.get(cmd, "")
                # 用户已经input完整command时，加None格让 menu not消失
                replace = cmd_name + " " if cmd_name == word else cmd_name
                yield Completion(
                    replace,
                    start_position=-len(word),
                    display=cmd,
                    display_meta=desc,
                )

        # /quit is CLI adapter 自process's，notin router 中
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
        """子command / parameter补全

        目前support：
        - /model <prefix>         → OpenRouter 模型directory fuzzy 补全
        - /model list <prefix>    → provider 补全
        - /model search <key>     → 自由input
        """
        # split：head is "/model"，rest is光标前已input'sparameter串
        head, _, rest = text.partition(" ")
        head = head.lower()

        if head in ("/model", "/provider"):
            yield from self._complete_model_arg(rest)
            return

    def _complete_model_arg(self, rest: str):
        """补全 /model 后面'sparameter（多源：别名 → models.dev → OpenRouter）

        用户input示意：
            /model so|               → 补 sonnet (alias)
            /model ki|               → 补 kimi-k2 (alias) + kimi-k2.6 (OpenRouter)
            /model anthropic/|       → 补所有 anthropic/* 模型
            /model list m|            → 补 provider
        """
        # 拆子command
        parts = rest.split()
        sub_is_list = (len(parts) >= 1 and parts[0].lower() in ("list", "ls"))
        # when前正in补's word
        word = parts[-1] if (parts and not rest.endswith(" ")) else ""

        # /model list <provider>
        if sub_is_list and (len(parts) == 2 or (len(parts) == 1 and rest.endswith(" "))):
            yield from self._complete_list_provider(word)
            return

        # /model <model-id> — notin子commandmode下
        if parts and parts[0].lower() in ("list", "ls", "search", "refresh", "show"):
            return

        wl = word.lower().strip()
        seen_keys = set()  # 去重

        # ── 1. 模型别名（最高优先级） ──
        try:
            from arh.llm.providers_def import MODEL_ALIASES, get_user_model_aliases

            # 用户 config 别名
            user_aliases = get_user_model_aliases()
            for alias, (prov, model, base_url) in user_aliases.items():
                if wl and not alias.startswith(wl):
                    continue
                display_key = f"alias:{alias}"
                if display_key in seen_keys:
                    continue
                seen_keys.add(display_key)
                meta = f"→ {prov}/{model}"
                if base_url:
                    meta += f" @ {base_url}"
                yield Completion(
                    alias,
                    start_position=-len(word),
                    display=f"{alias} (alias)",
                    display_meta=meta,
                )

            # 内建别名
            for alias, (prov, model) in MODEL_ALIASES.items():
                if wl and not alias.startswith(wl):
                    continue
                display_key = f"alias:{alias}"
                if display_key in seen_keys:
                    continue
                seen_keys.add(display_key)
                yield Completion(
                    alias,
                    start_position=-len(word),
                    display=f"{alias} (alias)",
                    display_meta=f"→ {prov}/{model}",
                )
        except Exception:
            pass

        # ── 2. provider/ format补全（如 /model anthropic/） ──
        if "/" in wl and not wl.startswith("http"):
            yield from self._complete_provider_slash(wl, word, seen_keys)
            # provider/ format下not再搜global模型
            return

        # ── 3. OpenRouter 模型directory ──
        try:
            from arh.llm.openrouter_catalog import search_models

            picks = search_models(wl, limit=10, only_tools=True)
            for m in picks:
                key = f"or:{m.id}"
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                ctx_k = f"{m.context_length // 1000}K" if m.context_length else "?"
                yield Completion(
                    m.id,
                    start_position=-len(word),
                    display=m.id,
                    display_meta=f"ctx={ctx_k} · {m.format_cost()}",
                )
        except Exception:
            pass

        # ── 4. models.dev directory（补充） ──
        if wl and len(seen_keys) < 15:
            try:
                from arh.llm.models_catalog import search_models as md_search

                results = md_search(wl, limit=5)
                for m in results:
                    full_id = f"{m.provider}/{m.id}"
                    key = f"md:{full_id}"
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    ctx_k = f"{m.context_length // 1000}K" if m.context_length else "?"
                    tools = "T" if m.supports_tools else "-"
                    vis = "V" if m.supports_vision else "-"
                    yield Completion(
                        full_id,
                        start_position=-len(word),
                        display=full_id,
                        display_meta=f"[{tools}{vis}] ctx={ctx_k}",
                    )
            except Exception:
                pass

    def _complete_list_provider(self, word: str):
        """补全 /model list <provider>"""
        try:
            from arh.llm.openrouter_catalog import list_providers
            provs = list_providers()
        except Exception:
            provs = []

        # 加入内建 provider（可能notin OpenRouter 中）
        try:
            from arh.llm.providers_def import list_provider_ids, PROVIDER_ALIASES
            builtin_ids = set(list_provider_ids())
            # 也加入别名
            alias_names = list(PROVIDER_ALIASES.keys())
            all_names = sorted(set(list(provs) + list(builtin_ids) + alias_names))
        except Exception:
            all_names = sorted(provs)

        wl = word.lower()
        for p in all_names:
            if not wl or p.startswith(wl):
                yield Completion(
                    p,
                    start_position=-len(word),
                    display=p,
                    display_meta="provider",
                )

    def _complete_provider_slash(self, wl: str, word: str, seen_keys: set):
        """补全 provider/ format（如 /model anthropic/ column出 anthropic 's模型）"""
        provider_part = wl.split("/", 1)[0]
        model_prefix = wl.split("/", 1)[1] if "/" in wl else ""

        try:
            from arh.llm.models_catalog import list_provider_models, get_model_info

            models = list_provider_models(provider_part, limit=15)
            for m_id in models:
                if model_prefix and not m_id.lower().startswith(model_prefix):
                    continue
                full_id = f"{provider_part}/{m_id}"
                key = f"md:{full_id}"
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                # 尝试get模型详情
                meta = ""
                info = get_model_info(provider_part, m_id)
                if info:
                    ctx_k = f"{info.context_length // 1000}K" if info.context_length else "?"
                    meta = f"ctx={ctx_k}"
                yield Completion(
                    full_id,
                    start_position=-len(word),
                    display=full_id,
                    display_meta=meta or "model",
                )
        except Exception:
            pass


class CommandAutoSuggest(AutoSuggest):
    """灰色 ghost text 实时建议

    用户input /us → row尾灰色display "age"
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

        # 非斜杠command：交给 history 兜底
        if not text.startswith("/"):
            if self._history is not None:
                return self._history.get_suggestion(buffer, document)
            return None

        # 已经inputNone格：not建议
        if " " in text:
            return None

        word = text[1:].lower()
        if not word:
            return None

        try:
            cmds = sorted(self._commands_provider() or [])
        except Exception:
            cmds = []

        # command补全to完整名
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
