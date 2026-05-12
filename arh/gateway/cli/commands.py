"""arh/gateway/cli/commands.py — CLI slash command registration

Originally, _register_gateway_commands + _register_hermes_style_commands from
arh/core/app.py were two methods totaling 1500+ lines jammed inside the ARHApp
class. Phase 4 extracted them into module-level functions.

Calling convention (inside ARHApp)::

    from arh.gateway.cli.commands import register_all_commands
    register_all_commands(app_instance, router_obj, runtime_obj)

Parameters:
  app     — ARHApp instance
  router  — Router instance (shortcut to app.gateway.router)
  runtime — AgentRuntime instance

Responsibilities:
- Register 51+ / command handlers on the router
- Register each skill as a /<skill-name> command
- Add Hermes-style high-frequency commands (clear/history/save/title/branch/...)
"""

def _register_gateway_commands(app, router, runtime) -> None:
    """Register slash-prefixed shortcut commands on the Gateway router

    Currently provides:
    - /resume <task_id>  — resume a task from a checkpoint
    - /tasks             — list TODOs for the current session
    - /checkpoints       — list recent checkpoints
    """
    
    async def cmd_resume(message, session, args):
        args = args.strip()
        if not args:
            return "Usage: /resume <task_id>"
        try:
            task_id = int(args.split()[0])
        except ValueError:
            return f"task_id must be an integer: {args!r}"

        # Inject contextvars then call runtime.resume
        from arh.runtime.current import (
            set_current_runtime, set_current_session,
            reset_current_runtime, reset_current_session,
        )
        rt_tok = set_current_runtime(runtime)
        sess_tok = set_current_session(session)
        try:
            response = await runtime.resume(task_id)
        finally:
            reset_current_runtime(rt_tok)
            reset_current_session(sess_tok)

        if response.is_error:
            return f"resume failed: {response.error_message}"
        return f"[Resumed from task #{task_id}] turns={response.turns}\n\n{response.reply}"

    async def cmd_tasks(message, session, args):
        from arh.runtime.task_store import task_store
        tasks = task_store.list(session_id=session.session_id, limit=50)
        if not tasks:
            return "No tasks in the current session"
        lines = [f"Session {session.session_id} tasks ({len(tasks)}):"]
        for t in tasks:
            lines.append(f"  {t.to_summary()}")
        return "\n".join(lines)

    async def cmd_checkpoints(message, session, args):
        from arh.runtime.checkpoint import checkpoint_store
        recent = checkpoint_store.list_recent(limit=20)
        if not recent:
            return "No checkpoints yet"
        lines = [f"Recent {len(recent)} checkpoints:"]
        for r in recent:
            lines.append(
                f"  task #{r['task_id']:<5} turn={r['turn']:<3} "
                f"saved={r['saved_at_iso']}"
            )
        lines.append("\nUse /resume <task_id> to resume a task")
        return "\n".join(lines)

    router.register_command("/resume", cmd_resume)
    router.register_command("/tasks", cmd_tasks)
    router.register_command("/checkpoints", cmd_checkpoints)

    # Phase M: /llm runtime configuration management
    async def cmd_llm(message, session, args):
        from arh.llm.runtime_override import get_runtime_override
        from arh.llm.provider_registry import provider_registry

        ov = get_runtime_override()
        args = args.strip()
        if not args or args == "show":
            lines = ["Runtime LLM override configuration:"]
            lines.append(ov.show())
            lines.append("")
            lines.append("Provider health status:")
            for p in provider_registry.list_all():
                lines.append(f"  {p.to_summary()}")
            return "\n".join(lines)
        elif args.startswith("set "):
            # set model=xxx / set temperature=0.5
            kv = args[4:].strip()
            if "=" not in kv:
                return "Usage: /llm set <key>=<value>"
            k, v = kv.split("=", 1)
            ov.set(k.strip(), v.strip())
            ov.save()
            # Invalidate ProviderCache on config change; next dispatch rebuilds with new config
            from arh.llm.provider_cache import invalidate as invalidate_provider_cache
            invalidate_provider_cache()
            return f"✓ Set {k.strip()}={v.strip()!r} (persisted to data/llm_state/runtime.json)"
        elif args.startswith("unset "):
            k = args[6:].strip()
            ov.unset(k)
            ov.save()
            from arh.llm.provider_cache import invalidate as invalidate_provider_cache
            invalidate_provider_cache()
            return f"✓ Unset {k}"
        elif args == "probe":
            await provider_registry.probe_all()
            return "✓ Re-probed. Use /llm show to view."
        else:
            return (
                "Usage:\n"
                "  /llm show               view current overrides + Provider status\n"
                "  /llm set key=value       set an override (persisted)\n"
                "  /llm unset key           unset an override\n"
                "  /llm probe               re-probe providers"
            )

    router.register_command("/llm", cmd_llm)

    # /mode — switch PermissionMode
    async def cmd_mode(message, session, args):
        from arh.runtime.permission_mode import (
            get_state, set_mode, PermissionMode, describe,
        )
        args = args.strip().lower()
        st = get_state(session.session_id)

        if not args:
            # Show current
            lines = [f"Current permission mode: **{st.mode.value}** — {describe(st.mode)}"]
            if st.mode == PermissionMode.PLAN:
                lines.append(f"  Reason: {st.plan_reason or '-'}")
            lines.append("")
            lines.append("Available modes:")
            for m in (PermissionMode.DEFAULT, PermissionMode.PLAN,
                      PermissionMode.ACCEPT_EDITS, PermissionMode.YOLO):
                marker = " ← current" if m == st.mode else ""
                lines.append(f"  /mode {m.value:<14} {describe(m)}{marker}")
            return "\n".join(lines)

        try:
            new_mode = PermissionMode(args)
        except ValueError:
            return f"Unknown mode {args!r}. Options: default / plan / accept_edits / yolo"
        set_mode(session.session_id, new_mode, reason="user command switch")
        return f"✓ Switched to **{new_mode.value}** mode — {describe(new_mode)}"

    router.register_command("/mode", cmd_mode)

    # /allow-rules — view/manage persisted allow rules
    async def cmd_allow_rules(message, session, args):
        from arh.runtime.allow_rules import allow_rule_store
        args = args.strip()
        if not args or args == "list":
            rules = allow_rule_store.list_all()
            if not rules:
                return "No command approval rules (never used 'a' for permanent allow)."
            lines = [f"Command approval rules ({len(rules)}):"]
            for r in rules:
                scope_tag = "🌐persistent" if r.is_persistent() else "⌛session"
                lines.append(
                    f"  {scope_tag} {r.fingerprint:<40} hit {r.hit_count} times"
                    f"  sample={r.sample_command[:60]!r}"
                )
            lines.append("")
            lines.append("Use /allow-rules remove <fingerprint> to delete a rule")
            lines.append("Use /allow-rules clear-session to clear session rules")
            return "\n".join(lines)
        if args == "clear-session":
            allow_rule_store.clear_session()
            return "✓ Cleared session rules (persistent rules kept)"
        if args.startswith("remove "):
            fp = args[len("remove "):].strip()
            if allow_rule_store.remove(fp):
                return f"✓ Deleted rule {fp}"
            return f"Rule not found: {fp}"
        return (
            "Usage:\n"
            "  /allow-rules                      view rules\n"
            "  /allow-rules clear-session         clear session rules\n"
            "  /allow-rules remove <fingerprint>  delete a specific rule"
        )

    router.register_command("/allow-rules", cmd_allow_rules)

    # ============ Basic commands (ported from hermes-agent CLI) ============

    # /help — list all commands
    async def cmd_help(message, session, args):
        cmds = sorted(router._command_handlers.keys())
        lines = ["**ARH Available Commands**", ""]
        descriptions = {
            "/help":         "List all commands",
            "/status":       "Session details (ID / model / workspace / totals)",
            "/copy":         "Copy last assistant reply to clipboard (/copy [N])",
            # ===== Session =====
            "/new":          "Start a new session (clear current conversation)",
            "/reset":        "Same as /new",
            "/clear":        "Clear screen + start new session",
            "/history":      "Show conversation history (/history [N])",
            "/save":         "Save current conversation as markdown file",
            "/retry":        "Resend the last user message",
            "/undo":         "Undo the last user+assistant pair",
            "/title":        "Rename the current conversation",
            "/branch":       "Branch session (fork based on current history)",
            "/fork":         "Same as /branch",
            "/compress":     "Manually compress conversation history (save tokens)",
            "/snap":         "Snapshot (hint: use arh backup)",
            "/snapshot":     "Same as /snap",
            "/stop":         "Abort the currently executing turn",
            "/background":   "Run prompt in background (non-blocking)",
            "/bg":           "Same as /background",
            "/btw":          "Ask a side question (not stored in history)",
            "/agents":       "Same as /tasks",
            "/tasks":        "List TODOs for the current session",
            "/queue":        "Queue next turn (does not interrupt current turn)",
            "/q":            "Same as /queue",
            "/steer":        "Inject steering at tool-call boundaries (real-time)",
            "/resume":       "Resume a task from checkpoint",
            # ===== Info =====
            "/profile":      "Show ARH_HOME / current profile",
            "/usage":        "Show current session token / tool stats",
            "/insights":     "Cross-session cumulative stats + estimated cost",
            "/platforms":    "Show channel/messaging status",
            "/gateway":      "Same as /platforms",
            "/debug":        "Generate debug report (environment + recent logs)",
            # ===== Configuration =====
            "/config":       "Show current configuration",
            "/model":        "Switch LLM model (/model gpt-4)",
            "/provider":     "Same as /model",
            "/personality":  "Switch AI personality (persisted to current conversation)",
            "/verbose":      "Toggle tool progress verbosity",
            "/yolo":         "Switch to YOLO mode (same as /mode yolo)",
            "/mode":         "Switch permission mode (default/plan/accept_edits/yolo)",
            "/allow-rules":  "View/manage command approval memory",
            "/llm":          "View/modify LLM provider configuration",
            # ===== Tools & Skills =====
            "/tools":        "List available tools",
            "/toolsets":     "Same as /tools",
            "/skills":       "List loaded skills (use /<name> to invoke)",
            "/cron":         "View scheduled tasks",
            "/reload":       "Reload .env",
            "/plugins":      "List loaded plugins",
            "/checkpoints":  "List recent checkpoints",
            "/env":          "View/re-probe environment info",
            # ===== Exit =====
            "/exit":         "Exit CLI (same as /quit)",
            "/quit":         "Exit CLI",
        }
        # Display in hermes-style categories
        CATEGORIES = [
            ("Session", [
                "/new", "/reset", "/clear", "/history", "/save",
                "/retry", "/undo", "/title", "/branch", "/fork",
                "/compress", "/snap", "/snapshot", "/stop",
                "/background", "/bg", "/btw",
                "/agents", "/tasks", "/queue", "/q", "/steer",
                "/status", "/resume",
            ]),
            ("Info", [
                "/profile", "/help", "/usage", "/insights",
                "/platforms", "/gateway", "/copy", "/debug",
            ]),
            ("Configuration", [
                "/config", "/model", "/provider", "/personality",
                "/verbose", "/yolo", "/mode", "/allow-rules", "/llm",
            ]),
            ("Tools & Skills", [
                "/tools", "/toolsets", "/skills", "/cron",
                "/reload", "/plugins", "/checkpoints", "/env",
            ]),
            ("Exit", ["/quit", "/exit"]),
        ]

        cmds_set = set(cmds)
        placed = set()

        lines = ["**Available Commands**", ""]
        for cat_name, cat_cmds in CATEGORIES:
            lines.append(f"  ── {cat_name} ──")
            for c in cat_cmds:
                if c not in cmds_set and c != "/quit":
                    continue
                desc = descriptions.get(c, "")
                placed.add(c)
                # Hermes style: command left align 16 chars, " - " separator description
                lines.append(f"    {c:<16} - {desc}")
            lines.append("")

        # Remaining commands (including /<skill-name>) in a separate group
        remaining = sorted(c for c in cmds if c not in placed)
        if remaining:
            lines.append(f"  ── Skill Commands ({len(remaining)}) ──")
            # Max command name length (for alignment)
            max_cmd_len = max(len(c) for c in remaining)
            # Description budget: total line width 80 - indent 4 - command - " - " 3 = remaining
            # CJK characters count as 2 width
            desc_budget_chars = max(40, 76 - 4 - max_cmd_len - 3)

            def _cjk_width(s):
                """Estimate display width of a string (CJK=2, ASCII=1)"""
                w = 0
                for ch in s:
                    w += 2 if ord(ch) > 0x4E00 else 1
                return w

            def _trunc_by_width(s, budget):
                """Truncate string by display width"""
                w = 0
                out = []
                for ch in s:
                    cw = 2 if ord(ch) > 0x4E00 else 1
                    if w + cw > budget - 1:
                        out.append("…")
                        break
                    out.append(ch)
                    w += cw
                return "".join(out)

            for c in remaining:
                desc = descriptions.get(c, "")
                if not desc:
                    try:
                        from arh.skills.loader import skill_loader
                        cmd_body = c.lstrip("/")
                        skill = (
                            skill_loader.get(cmd_body)
                            or skill_loader.get(cmd_body.replace("-", "_"))
                            or skill_loader.get(cmd_body.replace("_", "-"))
                        )
                        if skill:
                            tag = "🧠" if "learned" in (skill.file_path or "") else "⚡"
                            # Take the main stem of the description (first period/em-dash/comma)
                            raw = (skill.description or "").strip()
                            for sep in ("——", "。", "；", ",", " / "):
                                if sep in raw:
                                    raw = raw.split(sep)[0].strip()
                                    break
                            raw = _trunc_by_width(raw, desc_budget_chars - 3)
                            desc = f"{tag} {raw}"
                    except Exception:
                        pass
                lines.append(f"    {c:<{max_cmd_len}} - {desc}")
            lines.append("")

        lines.append("Tips:")
        lines.append("  • Press `a` to permanently exempt similar exec commands from approval")
        lines.append("  • `Alt+Enter` / `Esc+Enter` for newline; `Enter` to submit")
        lines.append("  • Type `/` to trigger command completion")
        return "\n".join(lines)

    router.register_command("/help", cmd_help)

    # /new /reset — clear current session
    async def cmd_new(message, session, args):
        from arh.data.conversation import conversation_manager
        from arh.runtime.task_store import task_store
        from arh.runtime.permission_mode import set_mode, PermissionMode

        cleared = []
        # Close current conversation
        if session.conversation_id:
            try:
                conversation_manager._deactivate_conversation(session.conversation_id)
                cleared.append("conversation history")
            except Exception as e:
                logger.debug(f"Failed to close conversation: {e}")
            # Next write will create a new one
            session.conversation_id = None

        # Clear all tasks for this session
        try:
            tasks = task_store.list(session_id=session.session_id, limit=200)
            for t in tasks:
                if t.status in ("pending", "in_progress"):
                    task_store.update(t.id, status="deleted")
            if tasks:
                cleared.append(f"{len(tasks)} task(s)")
        except Exception as e:
            logger.debug(f"Failed to clear tasks: {e}")

        # Reset PermissionMode to default
        set_mode(session.session_id, PermissionMode.DEFAULT, reason="/new reset")

        if not cleared:
            return "✓ Current session is already empty"
        return f"✓ Cleared: {' / '.join(cleared)}. Next input starts a new conversation."

    router.register_command("/new", cmd_new)
    router.register_command("/reset", cmd_new)

    # /retry — Resend last user message
    async def cmd_retry(message, session, args):
        from arh.data.conversation import conversation_manager
        if not session.conversation_id:
            return "✗ No active conversation; nothing to retry"
        history = conversation_manager.get_history(session.conversation_id, max_turns=200)
        if not history:
            return "✗ Conversation empty; nothing to retry"
        # Find the last user message
        last_user = None
        last_user_idx = -1
        for i in range(len(history) - 1, -1, -1):
            if history[i].get("role") == "user":
                last_user = history[i]
                last_user_idx = i
                break
        if not last_user:
            return "✗ No user message found"
        # Delete all messages after that user message
        new_history = history[:last_user_idx]
        conv = conversation_manager._get_conversation(session.conversation_id)
        if conv:
            conv.history = new_history
            conversation_manager._save_conversation(conv)
            conversation_manager._conv_cache[session.conversation_id] = conv
        return (
            f"✓ Last round undone. Please re-send your message (previous was: "
            f"{last_user.get('content', '')[:80]}...)"
        )

    router.register_command("/retry", cmd_retry)

    # /undo — undo the last user+assistant pair
    async def cmd_undo(message, session, args):
        from arh.data.conversation import conversation_manager
        if not session.conversation_id:
            return "✗ No active conversation"
        history = conversation_manager.get_history(session.conversation_id, max_turns=200)
        if len(history) < 2:
            return "✗ Less than one round; nothing to undo"
        # Remove last two entries
        new_history = history[:-2]
        conv = conversation_manager._get_conversation(session.conversation_id)
        if conv:
            conv.history = new_history
            conversation_manager._save_conversation(conv)
            conversation_manager._conv_cache[session.conversation_id] = conv
        return f"✓ Undone last 1 round ({len(new_history)} history entries retained)"

    router.register_command("/undo", cmd_undo)

    # /stop — abort current turn
    async def cmd_stop(message, session, args):
        scope = getattr(runtime, "_current_abort_scope", None)
        if scope is None:
            return "✗ No turn currently executing"
        try:
            scope.abort(reason="user /stop abort")
            return "✓ Abort signal sent; current turn will stop at the next tool-call boundary"
        except Exception as e:
            return f"✗ Abort failed: {e}"

    router.register_command("/stop", cmd_stop)

    # /usage — current session token stats (single line)
    # Price table (USD per 1M tokens, rough estimate)
    _PRICE_TABLE_USD_PER_1M = {
        "gpt-4": 30.0, "gpt-4o": 5.0, "gpt-4-turbo": 10.0,
        "gpt-3.5-turbo": 1.0,
        "claude-opus": 15.0, "claude-sonnet": 3.0, "claude-haiku": 0.25,
        "minimax/minimax-m2.7": 1.5,  # estimate
        "moonshot": 1.5,
        "qwen": 1.0,
        "default": 2.0,
    }

    def _estimate_cost_usd(model: str, tokens: int) -> float:
        mlow = (model or "").lower()
        for key, price in _PRICE_TABLE_USD_PER_1M.items():
            if key in mlow:
                return tokens * price / 1_000_000
        return tokens * _PRICE_TABLE_USD_PER_1M["default"] / 1_000_000

    async def cmd_usage(message, session, args):
        from arh.runtime.session_reflector import get_reflector
        from arh.core.config import get_config
        cfg = get_config()
        model = cfg.llm.model
        stats = get_reflector()._session_stats.get(session.session_id, {})
        tokens = stats.get("tokens", 0)
        tool_calls = stats.get("tool_calls", 0)
        turns = stats.get("turns", 0)
        cost_usd = _estimate_cost_usd(model, tokens)
        cost_cny = cost_usd * 7.2
        return (
            f"📊 Current session: "
            f"{tokens:,} tokens · "
            f"{turns} turns · "
            f"{tool_calls} tool calls · "
            f"≈ ${cost_usd:.4f} (¥{cost_cny:.3f}) "
            f"@ {model}"
        )

    router.register_command("/usage", cmd_usage)

    # /insights — cross-session cumulative stats (single line, references user preference)
    async def cmd_insights(message, session, args):
        try:
            days = int(args.strip()) if args.strip() else 7
        except ValueError:
            days = 7
        from arh.data.models import Conversation
        from arh.data.conversation import conversation_manager
        from arh.core.config import get_config
        from datetime import datetime, timedelta
        cutoff = datetime.utcnow() - timedelta(days=days)

        total_convs = total_msgs = total_tokens = 0
        try:
            db_session = conversation_manager._get_session()
            if db_session is not None:
                convs = db_session.query(Conversation).filter(
                    Conversation.updated_at >= cutoff
                ).all()
                total_convs = len(convs)
                total_msgs = sum(len(c.history or []) for c in convs)
                total_tokens = sum((c.token_usage or 0) for c in convs)
        except Exception as e:
            logger.warning(f"insights query failed: {e}")

        cfg = get_config()
        cost_usd = _estimate_cost_usd(cfg.llm.model, total_tokens)
        cost_cny = cost_usd * 7.2
        return (
            f"📈 Last {days} days: "
            f"{total_convs} conversations · "
            f"{total_msgs} messages · "
            f"{total_tokens:,} tokens · "
            f"≈ ${cost_usd:.3f} (¥{cost_cny:.2f})"
        )

    router.register_command("/insights", cmd_insights)

    # /compress — manually trigger context compression (ported from hermes /compress)
    async def cmd_compress(message, session, args):
        """Manually compress current conversation history"""
        from arh.data.conversation import conversation_manager
        from arh.core.context_engine import ContextEngine, _count_tokens_simple
        from arh.core.config import get_config
        from arh.llm.registry import llm_registry

        if not session.conversation_id:
            return "✗ No active conversation"

        history = conversation_manager.get_history(
            session.conversation_id, max_turns=200,
        )
        if len(history) < 4:
            return f"✗ Conversation too short ({len(history)} entries); no compression needed"

        tokens_before = _count_tokens_simple(history)

        # Prepare provider
        cfg = get_config()
        provider_cls = llm_registry.get(cfg.llm.provider)
        provider = provider_cls(cfg.llm.model_dump()) if provider_cls else None

        # Force compression (set small threshold)
        engine = ContextEngine(
            provider=provider,
            max_tokens=1,           # force trigger
            keep_recent_turns=3,
        )
        try:
            new_history = await engine.compact(history)
        except Exception as e:
            return f"✗ Compression failed: {e}"

        tokens_after = _count_tokens_simple(new_history)
        saved = tokens_before - tokens_after
        ratio = (saved / tokens_before * 100) if tokens_before else 0

        # Write back to conversation
        conv = conversation_manager._get_conversation(session.conversation_id)
        if conv:
            conv.history = new_history
            conversation_manager._save_conversation(conv)
            conversation_manager._conv_cache[session.conversation_id] = conv

        return (
            f"✓ Compressed: {len(history)} → {len(new_history)} entries · "
            f"{tokens_before} → {tokens_after} tokens · "
            f"saved {saved} tokens ({ratio:.1f}%)"
        )

    router.register_command("/compress", cmd_compress)

    # /personality — switch AI personality (persisted for current conversation)
    async def cmd_personality(message, session, args):
        from arh.interaction.persona import persona_manager
        from arh.data.conversation import conversation_manager

        args = args.strip()
        personas = persona_manager.list_all()
        if not args:
            # Show current + available list
            conv_id = session.conversation_id
            current = persona_manager.resolve_for_conversation(conv_id=conv_id)
            cur_id = current.id if current else "?"
            lines = [f"Current personality: **{cur_id}** — {current.name if current else ''}", ""]
            lines.append("Available personalities:")
            for p in personas:
                marker = " ← current" if p.id == cur_id else ""
                desc = (p.description or p.system_prompt[:60] + "...") if hasattr(p, 'description') else ""
                lines.append(f"  /personality {p.id:<14} {desc}{marker}")
            lines.append("")
            lines.append("Tip: create a custom personality with `/personality create <id> <system_prompt>` (not yet implemented)")
            return "\n".join(lines)

        # Switch
        target = persona_manager.get(args)
        if target is None:
            avail = ", ".join(p.id for p in personas)
            return f"✗ Personality '{args}' not found. Available: {avail}"

        # Persist to current conversation
        if not session.conversation_id:
            # No conversation yet — create one first
            session.conversation_id = conversation_manager.new_conversation(
                session.user_id or "_default",
            )

        conv = conversation_manager._get_conversation(session.conversation_id)
        if conv:
            conv.persona_id = args
            conversation_manager._save_conversation(conv)
            conversation_manager._conv_cache[session.conversation_id] = conv

        return (
            f"✓ Switched to personality **{target.id}**: {target.name}\n"
            f"From the next round, system prompt will inject this personality"
        )

    router.register_command("/personality", cmd_personality)

    # ============ /queue /steer /btw advanced interactions (ported from hermes) ============

    # /queue <prompt> — queue next turn (does not interrupt current turn)
    async def cmd_queue(message, session, args):
        args = args.strip()
        if not args:
            from arh.runtime.interaction_buffer import peek_queued
            q = peek_queued(session.session_id)
            if not q:
                return "(Queue is empty. Usage: `/queue <content for next turn>`)"
            lines = [f"📬 {len(q)} items in queue:"]
            for i, p in enumerate(q, 1):
                lines.append(f"  {i}. {p[:80]}{'...' if len(p) > 80 else ''}")
            return "\n".join(lines)

        from arh.runtime.interaction_buffer import push_queued
        n = push_queued(session.session_id, args)
        return (
            f"✓ Added to queue (position #{n}). "
            f"It will be dispatched as a new prompt once the current turn finishes."
        )

    router.register_command("/queue", cmd_queue)

    # /steer <prompt> — inject steering at tool-call boundaries (affects LLM in real time)
    async def cmd_steer(message, session, args):
        args = args.strip()
        if not args:
            from arh.runtime.interaction_buffer import peek_steer
            s = peek_steer(session.session_id)
            if not s:
                return "(No steer messages. Usage: `/steer <temporary guidance, e.g.: skip SVC, focus on RandomForest>`)"
            lines = [f"🎯 {len(s)} pending steer message(s):"]
            for i, p in enumerate(s, 1):
                lines.append(f"  {i}. {p[:80]}")
            return "\n".join(lines)

        from arh.runtime.interaction_buffer import push_steer
        n = push_steer(session.session_id, args)
        return (
            f"✓ Steer injected (queue #{n}). "
            f"It will be injected into the LLM's system message at the start of the next tool-call turn."
        )

    router.register_command("/steer", cmd_steer)

    # /btw <question> — side question (not stored in conversation history)
    async def cmd_btw(message, session, args):
        args = args.strip()
        if not args:
            return "Usage: `/btw <temporary question>` — won't enter conversation history; answered independently"

        # Fork a lightweight dispatch: call provider directly, bypass agent_loop / tools
        from arh.core.config import get_config
        from arh.llm.registry import llm_registry
        cfg = get_config()
        provider_cls = llm_registry.get(cfg.llm.provider)
        if provider_cls is None:
            return "✗ LLM provider not registered"
        provider = provider_cls(cfg.llm.model_dump())

        try:
            resp = await provider.chat(messages=[
                {"role": "system", "content": "Answer concisely in one paragraph (≤200 words); do not call tools."},
                {"role": "user", "content": args},
            ])
            return f"💬 BTW answer (not stored in history):\n\n{resp.content or '(empty reply)'}"
        except Exception as e:
            return f"✗ BTW call failed: {e}"

    router.register_command("/btw", cmd_btw)

    # /skills — list loaded skills
    async def cmd_skills(message, session, args):
        from arh.skills.loader import skill_loader
        names = skill_loader.list_skills()
        if not names:
            return "(No loaded skills)"
        lines = [f"**{len(names)} loaded skills**", ""]
        for name in sorted(names):
            skill = skill_loader.get(name)
            desc = skill.description if skill else ""
            # Mark learned skills
            tag = ""
            if skill and "learned" in (skill.file_path or ""):
                tag = " 🧠"
            lines.append(f"  `{name}`{tag} — {desc[:80]}")
        lines.append("")
        lines.append('Tip: tell the LLM "use the <skill-name> skill to ..." in conversation')
        return "\n".join(lines)

    router.register_command("/skills", cmd_skills)

    # /env — view / re-probe environment
    async def cmd_env(message, session, args):
        from arh.runtime.env_snapshot import get_snapshot, clear_snapshot, probe_environment
        args = args.strip().lower()
        if args == "probe" or args == "refresh":
            clear_snapshot()
            snap = probe_environment(cache_ttl=0)
            return f"✓ Re-probed environment\n\n{snap.to_prompt_block()}"
        snap = get_snapshot()
        if snap is None:
            return "✗ Environment probe not completed"
        return snap.to_prompt_block()

    router.register_command("/env", cmd_env)

    # /status — session details (session id / model / workspace / turn count)
    async def cmd_status(message, session, args):
        from arh.runtime.session_reflector import get_reflector
        from arh.runtime.permission_mode import get_state as get_perm
        from arh.core.config import get_config
        import os
        cfg = get_config()
        stats = get_reflector()._session_stats.get(session.session_id, {}) or {}
        perm = get_perm(session.session_id)

        lines = [
            "**📊 Session Status**",
            "",
            f"  Session ID     : `{session.session_id}`",
            f"  Channel        : `{session.channel}`",
            f"  User           : `{session.user_id or '-'}`",
            f"  Conversation   : `{session.conversation_id or '(not created)'}`",
            f"  Workspace      : `{os.getcwd()}`",
            f"  Permission     : `{perm.mode.value}`",
            "",
            "**🤖 LLM**",
            f"  Provider       : `{cfg.llm.provider}`",
            f"  Model          : `{cfg.llm.model}`",
            f"  Temperature    : `{cfg.llm.temperature}`",
            f"  Max tokens     : `{cfg.llm.max_tokens}`",
            "",
            "**📈 Current Session Totals**",
            f"  Turns          : {stats.get('turns', 0)}",
            f"  Tool calls     : {stats.get('tool_calls', 0)}",
            f"  Tokens         : {stats.get('tokens', 0):,}",
        ]
        return "\n".join(lines)

    router.register_command("/status", cmd_status)

    # /copy — copy the last assistant reply to system clipboard
    async def cmd_copy(message, session, args):
        if not session.conversation_id:
            return "✗ No active conversation"
        from arh.data.conversation import conversation_manager
        history = conversation_manager.get_history(session.conversation_id, max_turns=200)
        # Optional arg: /copy 2 means copy the 2nd-to-last reply
        idx_arg = args.strip()
        try:
            n = int(idx_arg) if idx_arg else 1
        except ValueError:
            n = 1

        count = 0
        target = None
        for msg in reversed(history):
            if msg.get("role") == "assistant":
                count += 1
                if count == n:
                    target = msg.get("content", "")
                    break
        if target is None:
            return f"✗ Cannot find the {n}th assistant reply in history"

        # Try several clipboard tools
        import subprocess, shutil
        copied = False
        err = ""
        for tool, args_ in [
            (["xclip", "-selection", "clipboard"], None),
            (["pbcopy"], None),
            (["wl-copy"], None),
            (["xsel", "--clipboard", "--input"], None),
        ]:
            if shutil.which(tool[0]) is None:
                continue
            try:
                p = subprocess.run(tool, input=target, text=True, timeout=3)
                if p.returncode == 0:
                    copied = True
                    break
            except Exception as e:
                err = str(e)
                continue

        preview = target[:100].replace("\n", " ")
        if copied:
            return f"✓ Copied reply #{n} to clipboard ({len(target)} chars):\n{preview}…"
        else:
            # Fall back to printing the full text
            return (
                f"⚠ No clipboard tool found (xclip/pbcopy/wl-copy/xsel), please install one.\n\n"
                f"--- Full text of reply #{n} ---\n{target}"
            )

    router.register_command("/copy", cmd_copy)

    # ============ Register each skill as a /<skill-name> command (ported from hermes) ============
    # Users can directly type `/arxiv GRPO reinforcement learning` to trigger the arxiv skill
    gateway_ref = app.gateway  # closure capture

    def _make_skill_handler(skill_name: str):
        async def handler(message, session, args):
            """Inject skill.prompt_template as context; args become the user request"""
            from arh.skills.loader import skill_loader
            skill = skill_loader.get(skill_name)
            if skill is None:
                return f"✗ skill '{skill_name}' not found (may have been unloaded)"

            user_input = (args or "").strip()
            if not user_input:
                # Empty args: show skill description + parameter info
                params_info = ""
                if skill.parameters:
                    params_info = "\n\n**Parameters**:\n" + "\n".join(
                        f"- `{k}`: {v.get('description', '')}"
                        f"{' (required)' if v.get('required') else ''}"
                        for k, v in skill.parameters.items()
                    )
                return (
                    f"## ⚡ Skill: {skill.name}\n\n"
                    f"{skill.description}\n"
                    f"{params_info}\n\n"
                    f"**Usage**: `/{skill_name.replace('_', '-')} <your request>`"
                )

            # Build skill context + user request together and send to agent
            skill_prefix = (
                f"[SYSTEM: The user invoked the '{skill.name}' skill. Follow the instructions below strictly.]\n\n"
                f"## Skill: {skill.name}\n"
                f"{skill.description}\n\n"
                f"### Skill Detailed Instructions:\n"
                f"{skill.prompt_template}\n\n"
                f"---\n\n"
                f"## User's Specific Request:\n"
                f"{user_input}\n"
            )

            # Use a UnifiedMessage through the default streaming runtime
            from arh.gateway.base import UnifiedMessage
            new_msg = UnifiedMessage(
                channel=getattr(message, "channel", "cli"),
                user_id=getattr(message, "user_id", "skill_user"),
                chat_id=getattr(message, "chat_id", "skill_chat"),
                content=skill_prefix,
                is_group=getattr(message, "is_group", False),
            )

            if gateway_ref is None or gateway_ref._default_stream_dispatch is None:
                return "✗ Streaming runtime not ready"

            try:
                from arh.runtime.request import AgentRequest
                from arh.core.stream_events import TextComplete
                req = AgentRequest(message=new_msg, session=session)
                pieces = []
                async for ev in gateway_ref._default_stream_dispatch(req):
                    if isinstance(ev, TextComplete) and ev.is_final:
                        pieces.append(ev.text)
                return "\n\n".join(pieces) or "(skill execution complete; no text reply)"
            except Exception as e:
                logger.error(f"skill {skill_name} execution failed: {e}", exc_info=True)
                return f"✗ skill '{skill_name}' execution error: {e}"

        return handler

    def _register_skill_commands():
        """Register each skill as a /<skill-name> command"""
        from arh.skills.loader import skill_loader
        for skill_name in skill_loader.list_skills():
            cmd = "/" + skill_name.replace("_", "-")
            if cmd in router._command_handlers:
                continue  # already has a built-in command with the same name; skip
            router.register_command(cmd, _make_skill_handler(skill_name))

    _register_skill_commands()
    # Allow SkillExtractor to re-register on hot-reload
    app._register_skill_commands_fn = _register_skill_commands

    # ============ Hermes-style high-frequency commands ============
    _register_hermes_style_commands(app, router, runtime)

def _register_hermes_style_commands(app, router, runtime) -> None:
    """Register 14 popular Hermes commands + 6 aliases

    Categories (matching hermes /help output order):
    - Session: /clear /history /save /title /branch(/fork) /background(/bg) /agents(alias /tasks)
    - Info:    /profile /platforms(/gateway) /debug
    - Config:  /config /model(/provider) /verbose /yolo(alias /mode yolo)
    - Tools:   /tools /cron /reload /plugins
    - Exit:    /exit (alias /quit)
    - Quick:   /q (alias /queue) /snap (alias /backup) /fork (alias /branch)
    """
    from arh.gateway.session_store import SessionInfo  # noqa
    import logging
    from datetime import datetime

    # ============ Session commands ============

    # /clear — clear screen + new session (= ANSI clear screen + invoke /new)
    async def cmd_clear(message, session, args):
        # Print ANSI clear screen directly (works on most terminals)
        import sys
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()
        # Then call /new
        new_h = router._command_handlers.get("/new")
        if new_h:
            return await new_h(message, session, args)
        return "✓ Screen cleared"

    router.register_command("/clear", cmd_clear)

    # /history — show current conversation history (last N entries)
    async def cmd_history(message, session, args):
        from arh.data.conversation import conversation_manager
        try:
            n = int(args.strip()) if args.strip() else 20
        except ValueError:
            n = 20
        if not session.conversation_id:
            return "(No active conversation)"
        history = conversation_manager.get_history(session.conversation_id, max_turns=n)
        if not history:
            return "(Conversation history is empty)"
        lines = [f"**Conversation History** (last {len(history)} entries)", ""]
        for i, m in enumerate(history, 1):
            role = m.get("role", "?")
            content = str(m.get("content") or "")[:200]
            emoji = {"user": "👤", "assistant": "🤖", "system": "⚙️"}.get(role, "·")
            lines.append(f"  {i:2d}. {emoji} **{role}**: {content}")
        return "\n".join(lines)

    router.register_command("/history", cmd_history)

    # /save — save current conversation as markdown
    async def cmd_save(message, session, args):
        from arh.data.conversation import conversation_manager
        from arh.core.paths import get_data_dir
        if not session.conversation_id:
            return "(No active conversation)"
        history = conversation_manager.get_history(session.conversation_id, max_turns=500)
        if not history:
            return "(Conversation empty; nothing to save)"

        output = args.strip()
        if not output:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            save_dir = get_data_dir() / "saved_conversations"
            save_dir.mkdir(parents=True, exist_ok=True)
            output = str(save_dir / f"conversation_{ts}.md")

        # Render as markdown
        lines = [
            f"# Conversation {session.conversation_id}",
            f"",
            f"**Saved**: {datetime.now().isoformat()}",
            f"**Channel**: {session.channel}",
            f"**Messages**: {len(history)}",
            f"",
            "---",
            "",
        ]
        for m in history:
            role = m.get("role", "?")
            content = str(m.get("content") or "")
            lines.append(f"### {role}")
            lines.append("")
            lines.append(content)
            lines.append("")
        try:
            from pathlib import Path
            Path(output).write_text("\n".join(lines), encoding="utf-8")
            return f"✓ Conversation saved to: `{output}` ({len(history)} messages)"
        except Exception as e:
            return f"✗ Save failed: {e}"

    router.register_command("/save", cmd_save)

    # /title — rename the current conversation
    async def cmd_title(message, session, args):
        args = args.strip()
        if not args:
            return "Usage: `/title <new title>`"
        from arh.data.conversation import conversation_manager
        if not session.conversation_id:
            return "(No active conversation; send a message first to create one)"
        conv = conversation_manager._get_conversation(session.conversation_id)
        if not conv:
            return "✗ Current conversation not found"
        old = conv.title
        conv.title = args[:200]
        conversation_manager._save_conversation(conv)
        conversation_manager._conv_cache[session.conversation_id] = conv
        return f"✓ Renamed: `{old or '(unnamed)'}` → `{conv.title}`"

    router.register_command("/title", cmd_title)

    # /branch — branch session (fork a new conversation based on current history)
    async def cmd_branch(message, session, args):
        from arh.data.conversation import conversation_manager
        if not session.conversation_id:
            return "(No active conversation)"
        old_history = conversation_manager.get_history(session.conversation_id, max_turns=500)
        new_title = args.strip() or f"branch-{datetime.now().strftime('%H%M%S')}"
        new_conv_id = conversation_manager.new_conversation(
            session.user_id or "_default",
            title=new_title,
        )
        # Copy history
        new_conv = conversation_manager._get_conversation(new_conv_id)
        if new_conv:
            new_conv.history = list(old_history)
            conversation_manager._save_conversation(new_conv)
            conversation_manager._conv_cache[new_conv_id] = new_conv
        old_id = session.conversation_id
        session.conversation_id = new_conv_id
        return (
            f"✓ Branched: from `{old_id[:8]}...` forked to `{new_conv_id[:8]}...` ({len(old_history)} history entries)\n"
            f"  Current session has switched to the new branch; the old one is preserved. Use `/title` to rename."
        )

    router.register_command("/branch", cmd_branch)
    router.register_command("/fork", cmd_branch)  # alias

    # /background <prompt> — run in background (fire-and-forget, result written to sessions/)
    async def cmd_background(message, session, args):
        args = args.strip()
        if not args:
            return "Usage: `/background <prompt>` — run a task in background; doesn't block the current session"
        # Use an asyncio task for async dispatch; result written to data/background_results/
        from arh.gateway.base import UnifiedMessage
        from arh.runtime.request import AgentRequest
        from arh.core.stream_events import TextComplete
        from arh.core.paths import get_data_dir
        import asyncio as _asyncio

        new_msg = UnifiedMessage(
            channel=getattr(message, "channel", "cli"),
            user_id=getattr(message, "user_id", "bg_user"),
            chat_id=f"bg_{datetime.now().strftime('%H%M%S')}",
            content=args,
            is_group=False,
        )

        gateway_disp = app.gateway._default_stream_dispatch if app.gateway else None
        if gateway_disp is None:
            return "✗ Streaming runtime not ready"

        bg_id = datetime.now().strftime("bg_%Y%m%d_%H%M%S")
        bg_dir = get_data_dir() / "background_results"
        bg_dir.mkdir(parents=True, exist_ok=True)
        output_file = bg_dir / f"{bg_id}.md"

        async def _run_bg():
            pieces = []
            try:
                req = AgentRequest(message=new_msg, session=session)
                async for ev in gateway_disp(req):
                    if isinstance(ev, TextComplete) and ev.is_final:
                        pieces.append(ev.text)
                text = "\n\n".join(pieces) or "(no text reply)"
            except Exception as e:
                text = f"✗ Background task error: {e}"
            try:
                output_file.write_text(
                    f"# Background Task: {bg_id}\n\n"
                    f"**Prompt**: {args}\n\n"
                    f"**Started**: {datetime.now().isoformat()}\n\n"
                    f"---\n\n{text}\n",
                    encoding="utf-8",
                )
            except Exception:
                pass

        _asyncio.create_task(_run_bg())
        return (
            f"✓ Dispatched background task `{bg_id}`\n"
            f"  Result will be written to `{output_file}`\n"
            f"  Use `cat {output_file}` to view, or `/agents` to see active tasks"
        )

    router.register_command("/background", cmd_background)
    router.register_command("/bg", cmd_background)  # alias

    # /q (queue alias)
    if "/queue" in router._command_handlers:
        router.register_command("/q", router._command_handlers["/queue"])

    # /agents (tasks alias)
    if "/tasks" in router._command_handlers:
        router.register_command("/agents", router._command_handlers["/tasks"])

    # /snap (backup alias — for now points to /tasks hint; real snapshot needs CLI subcommand)
    async def cmd_snap(message, session, args):
        return (
            "💡 For a full snapshot, use the CLI: `arh backup` (run outside ARH process)\n"
            "  Current session snapshot: `/checkpoints` for task-level checkpoints"
        )

    router.register_command("/snap", cmd_snap)
    router.register_command("/snapshot", cmd_snap)

    # ============ Info commands ============

    # /profile — show ARH_HOME / current profile
    async def cmd_profile(message, session, args):
        from arh.core.paths import get_arh_home, is_legacy_mode, display_home
        from arh.core.config import get_config
        cfg = get_config()
        mode = "legacy (repo-local)" if is_legacy_mode() else "user-home (~/.arh)"
        return (
            f"**ARH Profile**\n\n"
            f"  ARH_HOME       : `{display_home()}`\n"
            f"  Mode           : {mode}\n"
            f"  Config         : `{cfg.app_name}` (debug={cfg.debug})\n"
            f"  LLM            : `{cfg.llm.provider}/{cfg.llm.model}`\n"
            f"  Workspace      : `{__import__('os').getcwd()}`"
        )

    router.register_command("/profile", cmd_profile)

    # /platforms — show gateway channel status
    async def cmd_platforms(message, session, args):
        if app.gateway is None:
            return "✗ Gateway not started"
        lines = ["**📡 Channel Status**", ""]
        for ch, adapter in app.gateway.adapters.items():
            status = getattr(adapter, "_status", "?")
            cap = adapter.capabilities
            streaming = "✓" if cap.streaming else "✗"
            markdown = "✓" if cap.markdown else "✗"
            lines.append(f"  **{ch}**  status={status}  streaming={streaming}  markdown={markdown}")
        api_url = f"http://{app.gateway.config.gateway.host}:{app.gateway.config.gateway.port}"
        lines.append("")
        lines.append(f"  API: `{api_url}`")
        return "\n".join(lines)

    router.register_command("/platforms", cmd_platforms)
    router.register_command("/gateway", cmd_platforms)  # alias

    # /debug — generate debug report
    async def cmd_debug(message, session, args):
        import sys, platform
        from arh.core.paths import (
            get_arh_home, get_arh_log_path, display_home, is_legacy_mode,
        )
        from arh.core.config import get_config
        cfg = get_config()
        log_tail = ""
        try:
            lp = get_arh_log_path()
            if lp.exists():
                with open(lp, "r", encoding="utf-8") as f:
                    log_tail = "".join(f.readlines()[-30:])
        except Exception:
            pass
        return (
            f"**🩺 Debug Report**\n\n"
            f"```\n"
            f"Python:      {sys.version.split()[0]}\n"
            f"Platform:    {platform.system()} {platform.release()}\n"
            f"ARH_HOME:    {display_home()} ({'legacy' if is_legacy_mode() else 'user-home'})\n"
            f"Provider:    {cfg.llm.provider}\n"
            f"Model:       {cfg.llm.model}\n"
            f"Session ID:  {session.session_id}\n"
            f"Conv ID:     {session.conversation_id or '(none)'}\n"
            f"Channel:     {session.channel}\n"
            f"```\n\n"
            f"**Recent 30 log lines**:\n```\n{log_tail or '(none)'}\n```\n\n"
            f"Full log: `{get_arh_log_path()}`"
        )

    router.register_command("/debug", cmd_debug)

    # ============ Configuration commands ============

    # /config — equivalent to /llm show but more intuitive
    async def cmd_config(message, session, args):
        from arh.core.config import get_config
        from arh.core.paths import get_config_path
        args = args.strip()
        if args == "edit":
            return (
                "💡 Run outside ARH process: `arh config edit` to open config.yaml with $EDITOR\n"
                f"  Path: `{get_config_path()}`"
            )
        cfg = get_config()
        lines = [
            "**📋 Current Configuration**",
            "",
            f"  app_name      : {cfg.app_name}",
            f"  debug         : {cfg.debug}",
            f"  language      : {cfg.language}",
            "",
            "**LLM**",
            f"  provider      : {cfg.llm.provider}",
            f"  model         : {cfg.llm.model}",
            f"  base_url      : {cfg.llm.base_url or '(default)'}",
            f"  temperature   : {cfg.llm.temperature}",
            f"  max_tokens    : {cfg.llm.max_tokens}",
            f"  stream        : {cfg.llm.stream}",
            f"  fallback      : {'enabled' if cfg.llm.fallback.enabled else 'disabled'}",
            "",
            "**Gateway**",
            f"  host:port     : {cfg.gateway.host}:{cfg.gateway.port}",
            f"  channels      : {', '.join(cfg.gateway.enabled_channels)}",
            "",
            f"Path: `{get_config_path()}`",
            "",
            "Tip: `arh config edit` to edit; `/llm set key=value` for temporary override; `/model <name>` to switch models",
        ]
        return "\n".join(lines)

    router.register_command("/config", cmd_config)

    # /model <name> — Switch model (hermes style, based on switch_model pipeline)
    # support：
    #   /model                          — displaywhen前模型 + Usage
    #   /model list [provider]          — column出可用 provider/模型
    #   /model search <keyword>         — Fuzzy search models
    #   /model <id>                     — Switch to specified model
    #   /model <alias>                  — Alias switch (e.g., sonnet, gpt4o, deepseek-r1)
    #   /model <id> --global            — Switch and persist to config.yaml
    #   /model <id> --provider <p>      — Switch provider simultaneously
    #   /model <id> --base-url <url>    — Specify base_url
    #   /model <id> --api-key <key>     — Specify api_key
    #   /model refresh                  — Force refreshdirectorycache
    async def cmd_model(message, session, args):
        from arh.llm.model_switch import (
            switch_model, parse_model_flags,
            list_models, search_models_cmd,
        )
        from arh.core.config import get_config

        raw = (args or "").strip()

        # Noneparameter → displaywhen前 + Usage
        if not raw:
            try:
                cfg = get_config()
                current = f"{cfg.llm.provider}/{cfg.llm.model}"
            except Exception:
                current = "unknown"

            # Display active provider (if using swap_provider switched)
            if runtime and runtime.active_provider_id:
                current = f"{runtime.active_provider_id}/{runtime.active_model_id or cfg.llm.model}"

            return (
                f"**Current Model**：`{current}`\n\n"
                "**Usage**：\n"
                "  `/model <alias>`               — Alias switch (e.g., sonnet, gpt4o)\n"
                "  `/model <id>`                  — Switch to specified model\n"
                "  `/model <id> --global`         — 切换并写回 config.yaml\n"
                "  `/model <id> --provider <prov>` — 指定 provider\n"
                "  `/model <id> --base-url <url>`  — Specify base_url\n"
                "  `/model <id> --api-key <key>`   — Specify api_key\n"
                "  `/model list [provider]`        — column出可用 provider/模型\n"
                "  `/model search <keyword>`       — Fuzzy search models\n"
                "  `/model refresh`                — Force refreshdirectorycache\n\n"
                "**Alias Examples**：\n"
                "  `/model sonnet`       → anthropic/claude-sonnet-4\n"
                "  `/model gpt4o`       → openai/gpt-4o\n"
                "  `/model deepseek-r1` → deepseek/deepseek-reasoner\n"
                "  `/model o3`          → openai/o3\n\n"
                "**Full ID Examples**：\n"
                "  `/model openrouter/deepseek-r1` — 聚合器/模型format\n"
                "  `/model qwen-max --provider qwen`"
            )

        # --- parse flags ---
        model_input, explicit_provider, explicit_base_url, explicit_api_key, is_global = \
            parse_model_flags(raw)
        subcmd = model_input.split()[0] if model_input else ""

        # --- 子command ---
        if subcmd == "refresh":
            # 刷新 models.dev + OpenRouter cache
            count = 0
            try:
                from arh.llm.models_catalog import get_models_dev
                data = get_models_dev(force_refresh=True)
                count = sum(len(v) for v in data.values())
            except Exception:
                pass
            try:
                from arh.llm.openrouter_catalog import get_openrouter_models
                or_models = get_openrouter_models(force_refresh=True)
                if not count:
                    count = len(or_models)
            except Exception:
                pass
            return f"ed刷新模型directory（{count} models）"

        if subcmd in ("list", "ls"):
            prov = model_input.split()[1] if len(model_input.split()) >= 2 else ""
            return list_models(provider=prov)

        if subcmd == "search":
            key = " ".join(model_input.split()[1:]) if len(model_input.split()) >= 2 else ""
            if not key:
                return "Usage: `/model search <keyword>` e.g.: `/model search kimi`"
            return search_models_cmd(key)

        if subcmd == "show":
            from arh.llm.provider_registry import provider_registry
            lines = ["**ed注册 providers**："]
            for p in provider_registry.list_all():
                lines.append(f"  {p.to_summary()}")
            return "\n".join(lines)

        # --- Switch model（call switch_model 管道）---
        result = await switch_model(
            target=model_input,
            provider=explicit_provider,
            base_url=explicit_base_url,
            api_key=explicit_api_key,
            persist=is_global,
            runtime=runtime,
        )

        if not result.success:
            return f"切换failed：{result.error}"

        # 构建用户友好'soutput
        lines = [f"edSwitch model：`{result.provider_id}/{result.model_id}`"]

        # fromdirectory补充info
        model_info = None
        try:
            from arh.llm.models_catalog import find_model, get_model_info
            model_info = get_model_info(result.provider_id, result.model_id)
            if model_info is None:
                model_info = find_model(result.model_id)
        except Exception:
            pass
        if model_info is None:
            try:
                from arh.llm.openrouter_catalog import find_model as or_find
                model_info = or_find(result.model_id)
            except Exception:
                pass

        if model_info is not None:
            ctx = getattr(model_info, 'context_length', 0) or 0
            if ctx:
                lines.append(f"  Context: {ctx:,} tokens")
            max_out = getattr(model_info, 'max_output', 0) or 0
            if max_out:
                lines.append(f"  Max output: {max_out:,} tokens")
            cost = model_info.format_cost()
            if cost and cost not in ("free", "unknown", ""):
                lines.append(f"  Cost: {cost}")
            caps = model_info.format_capabilities()
            if caps and caps != "-":
                lines.append(f"  Capabilities: {caps}")
            if hasattr(model_info, 'supports_tools') and not model_info.supports_tools:
                lines.append(
                    "  WARNING: 此模型notsupport tool-calling，Agent 功能可能not可用"
                )

        if result.resolved_via_alias:
            lines.append(f"  别名parse: {result.resolved_via_alias} -> {result.provider_id}/{result.model_id}")
        if result.provider_changed:
            lines.append(f"  Provider ed切换")
        if result.transport == "anthropic_messages":
            lines.append(f"  Transport: anthropic_messages")

        persist_msg = "(session only -- 加 --global Persist)"
        if is_global:
            persist_msg = "edwrite config.yaml (--global)"
        lines.append(f"  {persist_msg}")

        return "\n".join(lines)

    router.register_command("/model", cmd_model)
    router.register_command("/provider", cmd_model)  # alias

    # /verbose — 切换Tool progress verbosity
    # 实现：通ed ARH_VERBOSE_TOOLS 环境变量影响 renderer
    async def cmd_verbose(message, session, args):
        import os as _os
        current = _os.environ.get("ARH_VERBOSE_TOOLS", "normal")
        cycle = ["off", "normal", "all", "verbose"]
        if not args.strip():
            # 切下一档
            idx = cycle.index(current) if current in cycle else 1
            new = cycle[(idx + 1) % len(cycle)]
        else:
            new = args.strip().lower()
            if new not in cycle:
                return f"✗ Unknown verbose level：{new}（optional: {', '.join(cycle)}）"
        _os.environ["ARH_VERBOSE_TOOLS"] = new
        return f"✓ Tool progress verbosity: `{current}` → `{new}`（Lost after restart, use config set to persist）"

    router.register_command("/verbose", cmd_verbose)

    # /yolo — alias to /mode yolo
    async def cmd_yolo(message, session, args):
        mode_h = router._command_handlers.get("/mode")
        if mode_h:
            return await mode_h(message, session, "yolo")
        return "✗ /mode command not registered"

    router.register_command("/yolo", cmd_yolo)

    # ============ Tools & Skills class ============

    # /tools — column出Available tools / enable / disable
    async def cmd_tools(message, session, args):
        from arh.tools.registry import tool_registry
        # 确保ed auto_discover
        if not tool_registry.list_tools():
            tool_registry.auto_discover()
        args = args.strip().split(maxsplit=1)
        sub = args[0] if args else "list"

        if sub == "list":
            names = sorted(tool_registry.list_tools())
            lines = [f"**🛠 Available tools**（{len(names)} total）", ""]
            for n in names:
                t = tool_registry.get_tool(n)
                if t is None:
                    continue
                is_ro = "🔍" if t.is_read_only() else "📝"
                desc = t.get_description()[:60] if hasattr(t, 'get_description') else ""
                lines.append(f"  {is_ro} `{n:<22}` {desc}")
            lines.append("")
            lines.append("说明: 🔍 = 只读  📝 = write（受权限mode约束）")
            return "\n".join(lines)
        return "Usage: `/tools list` (enable/disable not yet implemented)"

    router.register_command("/tools", cmd_tools)
    router.register_command("/toolsets", cmd_tools)  # alias

    # /cron — 定时task（ed有 scheduler，加查看入口）
    async def cmd_cron(message, session, args):
        try:
            from arh.core.scheduler import scheduler
            jobs = scheduler.get_jobs() if hasattr(scheduler, 'get_jobs') else []
        except Exception as e:
            return f"✗ 调度器not可用：{e}"
        if not jobs:
            return "(No scheduled tasks currently)"
        lines = [f"**⏰ 定时task**（{len(jobs)} total）", ""]
        for j in jobs:
            next_run = getattr(j, 'next_run_time', '?')
            lines.append(f"  - `{j.id}` next: {next_run}")
        return "\n".join(lines)

    router.register_command("/cron", cmd_cron)

    # /reload — 重新load .env
    async def cmd_reload(message, session, args):
        from arh.core.paths import get_env_path
        from arh.core.config import _load_env_file
        env_path = get_env_path()
        if not env_path.exists():
            return f"（{env_path} not存in）"
        _load_env_file(env_path)
        return f"✓ ed重新load `{env_path}`（注意：not会重启ed有 LLM provider）"

    router.register_command("/reload", cmd_reload)

    # /plugins — column出edload插件
    async def cmd_plugins(message, session, args):
        try:
            from arh.core.plugin import plugin_loader
            names = list(plugin_loader.plugins.keys())
        except Exception as e:
            return f"✗ 插件systemnot可用：{e}"
        if not names:
            return "（No plugins）"
        lines = [f"**🔌 插件**（{len(names)} total）", ""]
        for n in names:
            p = plugin_loader.plugins.get(n)
            version = getattr(p, 'version', '?')
            lines.append(f"  - `{n}` v{version}")
        return "\n".join(lines)

    router.register_command("/plugins", cmd_plugins)

    # ============ Exit class ============
    # /exit is CLI 内部process（adapter）；router 加一total别名让 /help display
    async def cmd_exit(message, session, args):
        return (
            "💡 退出请按 Ctrl+D orinput `/quit`（CLI 内部process）。\n"
            "  这totalcommand只in帮助columntable里出现，本身not退出。"
        )

    router.register_command("/exit", cmd_exit)


def register_all_commands(app, router, runtime) -> None:
    """注册所有 / command（统一入口，供 ARHApp call）"""
    if app.gateway is None or runtime is None:
        return
    _register_gateway_commands(app, router, runtime)
    # _register_gateway_commands 内部会in末尾调 _register_hermes_style_commands
