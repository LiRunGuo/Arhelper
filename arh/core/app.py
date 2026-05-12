"""
ARH 应用主类

参考 OpenClaw 的 Hub-Spoke 架构：
- App 变薄，只负责「加载配置 → 初始化子系统 → 装配 Gateway + Runtime → 启动」
- Gateway：中心化控制面（通道管理、会话、路由、安全）
- AgentRuntime：Agent 运行时（dispatch_stream 主入口 + ToolRegistry + SubAgent）
- Skill：声明式任务模板（.md + YAML frontmatter）

生命周期：
1. init(): 配置 → 数据库/缓存/记忆/LLM/Plugin/Crawler/Conversation/Persona/Skills
           → Gateway → AgentRuntime
2. start(): Gateway.start()  —— 阻塞，直到停止
3. stop(): Gateway.stop() + 各组件关闭
"""

from typing import Any, Dict, Optional

from arh.core.config import get_config
from arh.core.logger import setup_logger, get_logger
from arh.core.plugin import plugin_loader
from arh.core.scheduler import scheduler
from arh.gateway.gateway import Gateway
from arh.runtime import AgentRuntime, create_default_runtime


def _persist_config_value(dotted_key: str, value: object) -> None:
    """持久化 config.yaml 的某个 key（支持 'llm.model' 这种点分路径）

    用于 /model --global：把模型选择写回磁盘，下次启动默认使用
    """
    import yaml
    from arh.core.paths import get_config_path
    cfg_path = get_config_path()
    data: dict = {}
    if cfg_path.exists():
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    parts = dotted_key.split(".")
    cur = data
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    with open(cfg_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, allow_unicode=True, default_flow_style=False)


class ARHApp:
    """ARH 应用主类

    职责缩减：只做启动/停止协调。消息路由、会话、鉴权交给 Gateway。
    """

    def __init__(self, config_path: str = "config.yaml"):
        self.config_path = config_path
        self._running = False

        # 子系统
        self._db = None
        self._cache = None
        self._conversation_manager = None
        self._persona_manager = None

        # Gateway + Runtime（在 init 中创建）
        self.gateway: Optional[Gateway] = None
        self.runtime: Optional[AgentRuntime] = None

        # ServiceContainer：Phase 2 引入的 IoC 骨架
        # 当前包装现有的 15 个全局单例；后续 Phase 调用方可选用 container.get(name)
        # 取代 from xxx import singleton
        from arh.core.services import get_default_container
        self.services = get_default_container()

    async def init(self) -> None:
        """初始化应用"""
        # 1. 加载配置 & 日志
        config = get_config(self.config_path)
        level = 10 if config.debug else 20
        # 用 hermes 风格的 setup_logging（多文件分离 + Rotating + 默认无 console）
        from arh.core.logger import setup_logging
        setup_logging(log_level=level, mode="cli")
        logger = get_logger("arh")
        logger.info("=" * 50)
        logger.info("ARH - AI Research Helper 初始化中...")
        logger.info("=" * 50)

        # 2. 数据库
        try:
            from arh.data.database import DatabaseManager
            self._db = DatabaseManager(config.database.model_dump())
            self._db.create_tables()
            if config.database.wal_mode and config.database.engine == "sqlite":
                try:
                    with self._db.get_session() as session:
                        from sqlalchemy import text
                        session.execute(text("PRAGMA journal_mode=WAL"))
                        session.execute(text("PRAGMA synchronous=NORMAL"))
                        session.commit()
                except Exception:
                    pass
            logger.info("数据库初始化完成")
        except Exception as e:
            logger.error(f"数据库初始化失败: {e}")

        # 3. 缓存
        try:
            from arh.data.cache import CacheManager
            self._cache = CacheManager(config.redis.model_dump())
            await self._cache.init()
        except Exception as e:
            logger.warning(f"缓存初始化失败: {e}")

        # 4. 记忆系统
        try:
            from arh.interaction.memory import memory_manager
            memory_manager.persistent.memory_dir = config.memory.dir
            memory_manager.init()
            logger.info(f"记忆系统初始化完成: {config.memory.dir}")

            # Phase L: 初始化 memory_index 用于 BM25 召回
            from arh.interaction.memory_index import memory_index
            memory_index.init(config.memory.dir)
            logger.info("MemoryIndex (BM25) 初始化完成")
        except Exception as e:
            logger.warning(f"记忆系统初始化失败: {e}")

        # 5. LLM Providers
        from arh.llm.registry import llm_registry
        llm_registry.auto_discover()
        logger.info(f"LLM 提供商: {llm_registry.list_providers()}")

        # 5.5 Phase M: Provider 健康探测 + 运行时覆盖
        try:
            from arh.llm.provider_registry import provider_registry
            from arh.llm.runtime_override import get_runtime_override

            for provider_name in llm_registry.list_providers():
                # 对主 provider：传入实际配置的 base_url + api_key + model
                # （修复：之前只传 api_key，探测仍用预定义 URL 导致 OpenRouter 被误判 unreachable）
                if provider_name == config.llm.provider:
                    info = {
                        "api_key": config.llm.api_key,
                    }
                    if config.llm.base_url:
                        info["default_base_url"] = config.llm.base_url
                    if config.llm.model:
                        info["default_model"] = config.llm.model
                    provider_registry.register(provider_name, info=info)
                else:
                    provider_registry.register(provider_name, info={"api_key": ""})
            # 异步探测（fire and forget，不阻塞初始化）
            import asyncio
            asyncio.create_task(provider_registry.probe_all())

            # 加载运行时覆盖配置
            override = get_runtime_override()
            if override.overrides:
                logger.info(f"[RuntimeOverride] 活跃: {list(override.overrides.keys())}")
        except Exception as e:
            logger.warning(f"Provider 探测/运行时覆盖初始化失败: {e}")

        # 6. 插件
        await plugin_loader.load_plugins()
        logger.info(f"已加载插件: {list(plugin_loader.plugins.keys())}")

        # 7. 爬虫
        from arh.crawler.scheduler import crawl_scheduler
        self._register_crawlers(config)
        logger.info(f"已注册爬虫: {list(crawl_scheduler._crawlers.keys())}")

        # 8. ConversationManager
        from arh.data.conversation import conversation_manager
        conversation_manager._db = self._db
        self._conversation_manager = conversation_manager
        logger.info("ConversationManager 初始化完成")

        # 9. PersonaManager
        from arh.interaction.persona import persona_manager
        persona_manager._db = self._db
        persona_manager.init()
        self._persona_manager = persona_manager
        logger.info("PersonaManager 初始化完成")

        # 9.5 加载内置 Skills
        try:
            from arh.skills.loader import skill_loader
            count = skill_loader.load_builtin()
            # 额外加载 L3 学来的 skill（arh/skills/learned/ 或 ~/.arh/skills/learned/）
            try:
                from arh.runtime.skill_extractor import get_extractor
                ex = get_extractor()
                learned = ex.load_learned_skills(skill_loader)
                if learned > 0:
                    logger.info(f"已加载 {learned} 个 learned Skill（L3 自动提取）")
            except Exception as e:
                logger.debug(f"learned skills 加载失败: {e}")
            # 加载用户自定义 skill 目录（~/.arh/skills/）
            try:
                from arh.core.paths import get_skills_user_dir
                user_skills_dir = get_skills_user_dir()
                # 避免重复扫 learned（已由 skill_extractor 处理）
                import os as _os
                user_count = 0
                for child in user_skills_dir.iterdir() if user_skills_dir.exists() else []:
                    if child.is_dir() and child.name != "learned":
                        user_count += skill_loader.load_dir(str(child))
                    elif child.is_file() and child.suffix == ".md":
                        s = skill_loader.load_file(str(child))
                        if s:
                            skill_loader.register(s)
                            user_count += 1
                if user_count > 0:
                    logger.info(f"已加载 {user_count} 个用户自定义 Skill（{user_skills_dir}）")
            except Exception as e:
                logger.debug(f"user skills 加载失败: {e}")
            logger.info(f"已加载 {count} 个内置 Skill: {skill_loader.list_skills()}")
        except Exception as e:
            logger.warning(f"Skill 加载失败: {e}")

        # 9.6 启动时探测环境（python 解释器、可用 ML 包、git 状态）
        # 之后注入到 system prompt，避免 LLM 反复试探
        try:
            from arh.runtime.env_snapshot import probe_environment
            snap = probe_environment()
            logger.info(
                f"[EnvSnapshot] python={snap.python_executable}, "
                f"pkgs={[p['name'] for p in snap.available_packages]}"
            )
        except Exception as e:
            logger.warning(f"环境探测失败: {e}")

        # 10. 构建 Gateway
        self.gateway = Gateway(config=config, conversation_manager=self._conversation_manager)
        await self.gateway.init()

        # 11. 构建默认 AgentRuntime（dispatch_stream 是唯一引擎）
        self.runtime = create_default_runtime(
            adapters=self.gateway.adapters,
            interaction_config=config.interaction,
            max_turns=getattr(config.llm, "max_tool_turns", 30),
        )
        self.gateway.set_default_runtime(self.runtime.dispatch)
        self.gateway.set_default_stream_runtime(self.runtime.dispatch_stream)
        logger.info(f"AgentRuntime 构建完成: id={self.runtime.runtime_id} (流式接口已启用)")

        # 11.1 ServiceContainer 登记：所有全局单例都已初始化完毕
        # 后续 Phase 的代码可以从 container 取，绕开"from xxx import singleton"硬编码
        try:
            from arh.core.services import register_default_singletons
            register_default_singletons(self.services)
            # 把 db / cache / runtime / gateway 也登记进去（这些不是模块级单例）
            if self._db:
                self.services.register_instance("db", self._db)
            if self._cache:
                self.services.register_instance("cache", self._cache)
            self.services.register_instance("runtime", self.runtime)
            self.services.register_instance("gateway", self.gateway)
            logger.info(
                f"ServiceContainer 已登记 {len(self.services.list_services())} 个服务"
            )
        except Exception as e:
            logger.warning(f"ServiceContainer 登记失败（不影响主流程）: {e}")

        # 11.5 注册审批回调（CLI 优先，否则 fallback 到自动拒绝）
        try:
            from arh.runtime import approval_gate
            if "cli" in self.gateway.adapters:
                from arh.gateway.cli.adapter import cli_approval_callback
                approval_gate.set_approval_callback(cli_approval_callback)
                logger.info("已注册 CLI 审批回调")
        except Exception as e:
            logger.warning(f"审批回调注册失败: {e}")

        # 11.7 注册 Skill 提取审批回调
        try:
            if "cli" in self.gateway.adapters:
                from arh.gateway.cli.adapter import cli_skill_approval_callback
                self.runtime.set_skill_approval_callback(cli_skill_approval_callback)
                logger.info("已注册 CLI Skill 审批回调")
        except Exception as e:
            logger.debug(f"Skill 审批回调注册失败（将自动通过）: {e}")

        # 11.6 注册 Gateway 命令处理器（/resume / /tasks / /checkpoints）
        self._register_gateway_commands()

        # 12. 定时任务
        scheduler.start()

        logger.info("ARH 初始化完成！")

    async def start(self) -> None:
        """启动应用"""
        if self._running:
            get_logger("arh").warning("ARH 已处于运行状态")
            return
        self._running = True
        logger = get_logger("arh")
        logger.info("ARH 启动中...")

        if self.gateway is None:
            logger.error("Gateway 未初始化")
            return

        await self.gateway.start()

    async def stop(self) -> None:
        """停止应用"""
        if not self._running:
            return
        self._running = False
        logger = get_logger("arh")
        logger.info("ARH 停止中...")

        if self.gateway:
            await self.gateway.stop()

        await plugin_loader.unload_all()
        scheduler.shutdown()

        # 关闭后台进程管理器
        try:
            from arh.runtime.process_manager import process_manager
            await process_manager.shutdown()
        except Exception as e:
            logger.warning(f"ProcessManager 关闭失败: {e}")

        if self._cache:
            await self._cache.close()

        # 清空 Provider 缓存（释放 httpx Client 连接池）
        try:
            from arh.llm.provider_cache import invalidate as invalidate_provider_cache
            invalidate_provider_cache()
        except Exception:
            pass

        logger.info("ARH 已停止")

    # ---- Gateway 命令处理器 ----

    def _register_gateway_commands(self) -> None:
        """注册 / 前缀的快捷命令到 Gateway router

        当前提供：
        - /resume <task_id>  — 从 checkpoint 恢复任务
        - /tasks             — 列出当前会话的 TODO
        - /checkpoints       — 列出最近的 checkpoint
        """
        if self.gateway is None or self.runtime is None:
            return

        runtime = self.runtime
        router = self.gateway.router

        async def cmd_resume(message, session, args):
            args = args.strip()
            if not args:
                return "用法: /resume <task_id>"
            try:
                task_id = int(args.split()[0])
            except ValueError:
                return f"task_id 必须是整数: {args!r}"

            # 注入 contextvar 后调 runtime.resume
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
                return f"resume 失败: {response.error_message}"
            return f"[已从 task #{task_id} 恢复] turns={response.turns}\n\n{response.reply}"

        async def cmd_tasks(message, session, args):
            from arh.runtime.task_store import task_store
            tasks = task_store.list(session_id=session.session_id, limit=50)
            if not tasks:
                return "当前会话暂无任务"
            lines = [f"会话 {session.session_id} 的任务（{len(tasks)} 个）："]
            for t in tasks:
                lines.append(f"  {t.to_summary()}")
            return "\n".join(lines)

        async def cmd_checkpoints(message, session, args):
            from arh.runtime.checkpoint import checkpoint_store
            recent = checkpoint_store.list_recent(limit=20)
            if not recent:
                return "暂无 checkpoint"
            lines = [f"最近 {len(recent)} 个 checkpoint:"]
            for r in recent:
                lines.append(
                    f"  task #{r['task_id']:<5} turn={r['turn']:<3} "
                    f"saved={r['saved_at_iso']}"
                )
            lines.append("\n用 /resume <task_id> 恢复某个任务")
            return "\n".join(lines)

        router.register_command("/resume", cmd_resume)
        router.register_command("/tasks", cmd_tasks)
        router.register_command("/checkpoints", cmd_checkpoints)

        # Phase M: /llm 运行时配置管理
        async def cmd_llm(message, session, args):
            from arh.llm.runtime_override import get_runtime_override
            from arh.llm.provider_registry import provider_registry

            ov = get_runtime_override()
            args = args.strip()
            if not args or args == "show":
                lines = ["运行时 LLM 覆盖配置:"]
                lines.append(ov.show())
                lines.append("")
                lines.append("Provider 健康状态:")
                for p in provider_registry.list_all():
                    lines.append(f"  {p.to_summary()}")
                return "\n".join(lines)
            elif args.startswith("set "):
                # set model=xxx / set temperature=0.5
                kv = args[4:].strip()
                if "=" not in kv:
                    return "用法: /llm set <key>=<value>"
                k, v = kv.split("=", 1)
                ov.set(k.strip(), v.strip())
                ov.save()
                # 配置变更失效 ProviderCache，下次 dispatch 用新配置重建
                from arh.llm.provider_cache import invalidate as invalidate_provider_cache
                invalidate_provider_cache()
                return f"✓ 已设置 {k.strip()}={v.strip()!r}（持久化到 data/llm_state/runtime.json）"
            elif args.startswith("unset "):
                k = args[6:].strip()
                ov.unset(k)
                ov.save()
                from arh.llm.provider_cache import invalidate as invalidate_provider_cache
                invalidate_provider_cache()
                return f"✓ 已取消 {k}"
            elif args == "probe":
                await provider_registry.probe_all()
                return "✓ 已重新探测，用 /llm show 查看"
            else:
                return (
                    "用法:\n"
                    "  /llm show               查看当前覆盖 + Provider 状态\n"
                    "  /llm set key=value      设置覆盖（持久化）\n"
                    "  /llm unset key          取消某项覆盖\n"
                    "  /llm probe              重新探测 Provider"
                )

        router.register_command("/llm", cmd_llm)

        # /mode — 切换 PermissionMode
        async def cmd_mode(message, session, args):
            from arh.runtime.permission_mode import (
                get_state, set_mode, PermissionMode, describe,
            )
            args = args.strip().lower()
            st = get_state(session.session_id)

            if not args:
                # 显示当前
                lines = [f"当前权限模式：**{st.mode.value}** — {describe(st.mode)}"]
                if st.mode == PermissionMode.PLAN:
                    lines.append(f"  进入原因：{st.plan_reason or '-'}")
                lines.append("")
                lines.append("可切换：")
                for m in (PermissionMode.DEFAULT, PermissionMode.PLAN,
                          PermissionMode.ACCEPT_EDITS, PermissionMode.YOLO):
                    marker = " ← 当前" if m == st.mode else ""
                    lines.append(f"  /mode {m.value:<14} {describe(m)}{marker}")
                return "\n".join(lines)

            try:
                new_mode = PermissionMode(args)
            except ValueError:
                return f"未知模式 {args!r}。可选：default / plan / accept_edits / yolo"
            set_mode(session.session_id, new_mode, reason="用户命令切换")
            return f"✓ 已切换到 **{new_mode.value}** 模式 — {describe(new_mode)}"

        router.register_command("/mode", cmd_mode)

        # /allow-rules — 查看/清理持久化 allow 规则
        async def cmd_allow_rules(message, session, args):
            from arh.runtime.allow_rules import allow_rule_store
            args = args.strip()
            if not args or args == "list":
                rules = allow_rule_store.list_all()
                if not rules:
                    return "当前没有命令审批规则（没有用过 'a' 永久允许）。"
                lines = [f"命令审批规则（{len(rules)} 条）："]
                for r in rules:
                    scope_tag = "🌐持久" if r.is_persistent() else "⌛会话"
                    lines.append(
                        f"  {scope_tag} {r.fingerprint:<40} 命中 {r.hit_count} 次"
                        f"  sample={r.sample_command[:60]!r}"
                    )
                lines.append("")
                lines.append("用 /allow-rules remove <fingerprint> 删除某条规则")
                lines.append("用 /allow-rules clear-session 清空本次会话规则")
                return "\n".join(lines)
            if args == "clear-session":
                allow_rule_store.clear_session()
                return "✓ 已清空 session 规则（持久化规则保留）"
            if args.startswith("remove "):
                fp = args[len("remove "):].strip()
                if allow_rule_store.remove(fp):
                    return f"✓ 已删除规则 {fp}"
                return f"未找到规则 {fp}"
            return (
                "用法:\n"
                "  /allow-rules                      查看规则\n"
                "  /allow-rules clear-session         清空 session 规则\n"
                "  /allow-rules remove <fingerprint>  删除某条规则"
            )

        router.register_command("/allow-rules", cmd_allow_rules)

        # ============ 新增基础命令（参考 hermes-agent CLI） ============

        # /help — 列出所有命令
        async def cmd_help(message, session, args):
            cmds = sorted(router._command_handlers.keys())
            lines = ["**ARH 可用命令**", ""]
            descriptions = {
                "/help":         "列出所有命令",
                "/status":       "会话详情（ID / 模型 / workspace / 累计）",
                "/copy":         "复制最后一条回复到剪贴板（/copy [N]）",
                # ===== Session =====
                "/new":          "开新会话（清空当前对话）",
                "/reset":        "同 /new",
                "/clear":        "清屏 + 开新会话",
                "/history":      "显示对话历史（/history [N]）",
                "/save":         "保存当前对话为 markdown 文件",
                "/retry":        "重发上一轮 user 消息",
                "/undo":         "撤回最后一对 user+assistant",
                "/title":        "重命名当前 conversation",
                "/branch":       "分支会话（基于当前历史 fork）",
                "/fork":         "同 /branch",
                "/compress":     "手动压缩对话历史（节省 tokens）",
                "/snap":         "快照（提示用 arh backup）",
                "/snapshot":     "同 /snap",
                "/stop":         "中止当前正在执行的 turn",
                "/background":   "后台执行 prompt（不阻塞当前会话）",
                "/bg":           "同 /background",
                "/btw":          "顺带问个旁支问题（不进 history）",
                "/agents":       "同 /tasks",
                "/tasks":        "列出当前会话的 TODO",
                "/queue":        "排队下一轮（不打断当前 turn）",
                "/q":            "同 /queue",
                "/steer":        "工具调用边界注入指令（实时调整方向）",
                "/resume":       "从 checkpoint 恢复任务",
                # ===== Info =====
                "/profile":      "显示 ARH_HOME / 当前 profile",
                "/usage":        "显示当前会话 token / 工具统计",
                "/insights":     "跨会话累计统计 + 估算成本",
                "/platforms":    "显示通道/messaging 状态",
                "/gateway":      "同 /platforms",
                "/debug":        "生成调试报告（环境 + 最近日志）",
                # ===== Configuration =====
                "/config":       "显示当前配置",
                "/model":         "切换 LLM 模型（/model gpt-4）",
                "/provider":     "同 /model",
                "/personality":  "切换 AI 人格（持久化到当前对话）",
                "/verbose":      "切换工具进度详细度",
                "/yolo":         "切到 YOLO 模式（同 /mode yolo）",
                "/mode":         "切换权限模式（default/plan/accept_edits/yolo）",
                "/allow-rules":  "查看/管理命令审批记忆",
                "/llm":          "查看/修改 LLM 提供商配置",
                # ===== Tools & Skills =====
                "/tools":        "列出可用工具",
                "/toolsets":     "同 /tools",
                "/skills":       "列出已加载 skill（/<name> 直接调用）",
                "/cron":         "查看定时任务",
                "/reload":       "重新加载 .env",
                "/plugins":      "列出已加载插件",
                "/checkpoints":  "列出最近的 checkpoint",
                "/env":          "查看/重新探测环境信息",
                # ===== Exit =====
                "/exit":         "退出 CLI（同 /quit）",
                "/quit":         "退出 CLI",
            }
            # 按 hermes 风格分类展示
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
                    # Hermes 风格：命令左对齐 16 字符，" - " 分隔 description
                    lines.append(f"    {c:<16} - {desc}")
                lines.append("")

            # 剩余命令（包括 /<skill-name>）单独一组
            remaining = sorted(c for c in cmds if c not in placed)
            if remaining:
                lines.append(f"  ── Skill Commands ({len(remaining)}) ──")
                # 命令名最大长度（用于对齐）
                max_cmd_len = max(len(c) for c in remaining)
                # 描述预算：总行宽 80 - 缩进 4 - 命令 - " - " 3 = 剩余
                # 中文字符按 2 宽度算
                desc_budget_chars = max(40, 76 - 4 - max_cmd_len - 3)

                def _cjk_width(s):
                    """估算字符串显示宽度（中文 2，英文 1）"""
                    w = 0
                    for ch in s:
                        w += 2 if ord(ch) > 0x4E00 else 1
                    return w

                def _trunc_by_width(s, budget):
                    """按显示宽度截断字符串"""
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
                                # 只取描述的主干（截第一个句号/"——"/逗号）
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
            lines.append("  • 按 `a` 让同类 exec 命令永久免审批")
            lines.append("  • `Alt+Enter` / `Esc+Enter` 输入换行；`Enter` 直接提交")
            lines.append("  • 输入 `/` 触发命令补全")
            return "\n".join(lines)

        router.register_command("/help", cmd_help)

        # /new /reset — 清空当前会话
        async def cmd_new(message, session, args):
            from arh.data.conversation import conversation_manager
            from arh.runtime.task_store import task_store
            from arh.runtime.permission_mode import set_mode, PermissionMode

            cleared = []
            # 关闭当前 conversation
            if session.conversation_id:
                try:
                    conversation_manager._deactivate_conversation(session.conversation_id)
                    cleared.append("对话历史")
                except Exception as e:
                    logger.debug(f"关闭对话失败: {e}")
                # 让下次写入新建一个
                session.conversation_id = None

            # 清当前 session 的所有 task
            try:
                tasks = task_store.list(session_id=session.session_id, limit=200)
                for t in tasks:
                    if t.status in ("pending", "in_progress"):
                        task_store.update(t.id, status="deleted")
                if tasks:
                    cleared.append(f"{len(tasks)} 个 task")
            except Exception as e:
                logger.debug(f"清 task 失败: {e}")

            # 重置 PermissionMode 到 default
            set_mode(session.session_id, PermissionMode.DEFAULT, reason="/new 重置")

            if not cleared:
                return "✓ 当前会话已是空的"
            return f"✓ 已清空：{' / '.join(cleared)}。下次输入即开新对话。"

        router.register_command("/new", cmd_new)
        router.register_command("/reset", cmd_new)

        # /retry — 重发最后一条 user 消息
        async def cmd_retry(message, session, args):
            from arh.data.conversation import conversation_manager
            if not session.conversation_id:
                return "✗ 当前没有活跃对话，没有可重试的消息"
            history = conversation_manager.get_history(session.conversation_id, max_turns=200)
            if not history:
                return "✗ 对话为空，无可重试"
            # 找最后一个 user 消息
            last_user = None
            last_user_idx = -1
            for i in range(len(history) - 1, -1, -1):
                if history[i].get("role") == "user":
                    last_user = history[i]
                    last_user_idx = i
                    break
            if not last_user:
                return "✗ 未找到 user 消息"
            # 删除该 user 之后的所有消息
            new_history = history[:last_user_idx]
            conv = conversation_manager._get_conversation(session.conversation_id)
            if conv:
                conv.history = new_history
                conversation_manager._save_conversation(conv)
                conversation_manager._conv_cache[session.conversation_id] = conv
            return (
                f"✓ 已撤回最后一轮。请重新发送您的消息（上一条是："
                f"{last_user.get('content', '')[:80]}...）"
            )

        router.register_command("/retry", cmd_retry)

        # /undo — 撤回最后一对 user+assistant
        async def cmd_undo(message, session, args):
            from arh.data.conversation import conversation_manager
            if not session.conversation_id:
                return "✗ 当前没有活跃对话"
            history = conversation_manager.get_history(session.conversation_id, max_turns=200)
            if len(history) < 2:
                return "✗ 对话不足一轮，无可撤回"
            # 删最后两条
            new_history = history[:-2]
            conv = conversation_manager._get_conversation(session.conversation_id)
            if conv:
                conv.history = new_history
                conversation_manager._save_conversation(conv)
                conversation_manager._conv_cache[session.conversation_id] = conv
            return f"✓ 已撤回最后 1 轮（保留 {len(new_history)} 条历史）"

        router.register_command("/undo", cmd_undo)

        # /stop — 中止当前 turn
        async def cmd_stop(message, session, args):
            scope = getattr(runtime, "_current_abort_scope", None)
            if scope is None:
                return "✗ 当前没有正在执行的 turn"
            try:
                scope.abort(reason="用户 /stop 中止")
                return "✓ 已发送中止信号，当前 turn 会在下一次工具调用边界停止"
            except Exception as e:
                return f"✗ 中止失败: {e}"

        router.register_command("/stop", cmd_stop)

        # /usage — 当前会话 token 统计（极简一行）
        # 价格表（USD per 1M tokens，粗略估算）
        _PRICE_TABLE_USD_PER_1M = {
            "gpt-4": 30.0, "gpt-4o": 5.0, "gpt-4-turbo": 10.0,
            "gpt-3.5-turbo": 1.0,
            "claude-opus": 15.0, "claude-sonnet": 3.0, "claude-haiku": 0.25,
            "minimax/minimax-m2.7": 1.5,  # 估算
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
                f"📊 当前会话："
                f"{tokens:,} tokens · "
                f"{turns} turns · "
                f"{tool_calls} 次工具 · "
                f"≈ ${cost_usd:.4f} (¥{cost_cny:.3f}) "
                f"@ {model}"
            )

        router.register_command("/usage", cmd_usage)

        # /insights — 跨会话累计（极简一行，参考用户选择）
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
                logger.warning(f"insights 查询失败: {e}")

            cfg = get_config()
            cost_usd = _estimate_cost_usd(cfg.llm.model, total_tokens)
            cost_cny = cost_usd * 7.2
            return (
                f"📈 近 {days} 天："
                f"{total_convs} 会话 · "
                f"{total_msgs} 条消息 · "
                f"{total_tokens:,} tokens · "
                f"≈ ${cost_usd:.3f} (¥{cost_cny:.2f})"
            )

        router.register_command("/insights", cmd_insights)

        # /compress — 手动触发上下文压缩（参考 hermes /compress）
        async def cmd_compress(message, session, args):
            """手动压缩当前对话历史"""
            from arh.data.conversation import conversation_manager
            from arh.core.context_engine import ContextEngine, _count_tokens_simple
            from arh.core.config import get_config
            from arh.llm.registry import llm_registry

            if not session.conversation_id:
                return "✗ 当前没有活跃对话"

            history = conversation_manager.get_history(
                session.conversation_id, max_turns=200,
            )
            if len(history) < 4:
                return f"✗ 对话太短（{len(history)} 条），无需压缩"

            tokens_before = _count_tokens_simple(history)

            # 准备 provider
            cfg = get_config()
            provider_cls = llm_registry.get(cfg.llm.provider)
            provider = provider_cls(cfg.llm.model_dump()) if provider_cls else None

            # 强制压缩（设小阈值）
            engine = ContextEngine(
                provider=provider,
                max_tokens=1,           # 强制触发
                keep_recent_turns=3,
            )
            try:
                new_history = await engine.compact(history)
            except Exception as e:
                return f"✗ 压缩失败: {e}"

            tokens_after = _count_tokens_simple(new_history)
            saved = tokens_before - tokens_after
            ratio = (saved / tokens_before * 100) if tokens_before else 0

            # 写回 conversation
            conv = conversation_manager._get_conversation(session.conversation_id)
            if conv:
                conv.history = new_history
                conversation_manager._save_conversation(conv)
                conversation_manager._conv_cache[session.conversation_id] = conv

            return (
                f"✓ 已压缩：{len(history)} → {len(new_history)} 条 · "
                f"{tokens_before} → {tokens_after} tokens · "
                f"节省 {saved} tokens ({ratio:.1f}%)"
            )

        router.register_command("/compress", cmd_compress)

        # /personality — 切换 AI 人格（对当前对话持久化）
        async def cmd_personality(message, session, args):
            from arh.interaction.persona import persona_manager
            from arh.data.conversation import conversation_manager

            args = args.strip()
            personas = persona_manager.list_all()
            if not args:
                # 显示当前 + 可选列表
                conv_id = session.conversation_id
                current = persona_manager.resolve_for_conversation(conv_id=conv_id)
                cur_id = current.id if current else "?"
                lines = [f"当前人格：**{cur_id}** — {current.name if current else ''}", ""]
                lines.append("可选人格：")
                for p in personas:
                    marker = " ← 当前" if p.id == cur_id else ""
                    desc = (p.description or p.system_prompt[:60] + "...") if hasattr(p, 'description') else ""
                    lines.append(f"  /personality {p.id:<14} {desc}{marker}")
                lines.append("")
                lines.append("提示：可创建自定义人格 `/personality create <id> <system_prompt>`（暂未实现）")
                return "\n".join(lines)

            # 切换
            target = persona_manager.get(args)
            if target is None:
                avail = ", ".join(p.id for p in personas)
                return f"✗ 未找到人格 '{args}'。可选: {avail}"

            # 持久化到当前 conversation
            if not session.conversation_id:
                # 还没有 conversation —— 先创建一个
                session.conversation_id = conversation_manager.new_conversation(
                    session.user_id or "_default",
                )

            conv = conversation_manager._get_conversation(session.conversation_id)
            if conv:
                conv.persona_id = args
                conversation_manager._save_conversation(conv)
                conversation_manager._conv_cache[session.conversation_id] = conv

            return (
                f"✓ 已切换到人格 **{target.id}**：{target.name}\n"
                f"下一轮起 system prompt 会注入此人格"
            )

        router.register_command("/personality", cmd_personality)

        # ============ /queue /steer /btw 高级交互（参考 hermes） ============

        # /queue <prompt> — 排队下一轮（不打断当前 turn）
        async def cmd_queue(message, session, args):
            args = args.strip()
            if not args:
                from arh.runtime.interaction_buffer import peek_queued
                q = peek_queued(session.session_id)
                if not q:
                    return "（队列为空。用法：`/queue <下一轮要问的内容>`）"
                lines = [f"📬 队列中 {len(q)} 条："]
                for i, p in enumerate(q, 1):
                    lines.append(f"  {i}. {p[:80]}{'...' if len(p) > 80 else ''}")
                return "\n".join(lines)

            from arh.runtime.interaction_buffer import push_queued
            n = push_queued(session.session_id, args)
            return (
                f"✓ 已加入队列（位置 #{n}）。"
                f"当前 turn 完成后会作为新 prompt 自动发起。"
            )

        router.register_command("/queue", cmd_queue)

        # /steer <prompt> — 工具调用边界注入指令（实时影响 LLM）
        async def cmd_steer(message, session, args):
            args = args.strip()
            if not args:
                from arh.runtime.interaction_buffer import peek_steer
                s = peek_steer(session.session_id)
                if not s:
                    return "（暂无 steer 消息。用法：`/steer <临时指导，比如：跳过 SVC，专注 RandomForest>`）"
                lines = [f"🎯 待注入 steer 消息 {len(s)} 条："]
                for i, p in enumerate(s, 1):
                    lines.append(f"  {i}. {p[:80]}")
                return "\n".join(lines)

            from arh.runtime.interaction_buffer import push_steer
            n = push_steer(session.session_id, args)
            return (
                f"✓ Steer 已注入（队列 #{n}）。"
                f"下个工具调用 turn 开始时会注入到 LLM 的 system message。"
            )

        router.register_command("/steer", cmd_steer)

        # /btw <question> — 旁支问题（不进 conversation history）
        async def cmd_btw(message, session, args):
            args = args.strip()
            if not args:
                return "用法：`/btw <临时问题>` —— 不会进入对话历史，独立回答"

            # fork 一个轻量 dispatch：直接调 provider，不走 agent_loop / 工具
            from arh.core.config import get_config
            from arh.llm.registry import llm_registry
            cfg = get_config()
            provider_cls = llm_registry.get(cfg.llm.provider)
            if provider_cls is None:
                return "✗ LLM provider 未注册"
            provider = provider_cls(cfg.llm.model_dump())

            try:
                resp = await provider.chat(messages=[
                    {"role": "system", "content": "用一段简短回答（≤200 字），不调用工具。"},
                    {"role": "user", "content": args},
                ])
                return f"💬 BTW 回答（不进 history）：\n\n{resp.content or '(空回复)'}"
            except Exception as e:
                return f"✗ BTW 调用失败: {e}"

        router.register_command("/btw", cmd_btw)

        # /skills — 列出已加载的 skill
        async def cmd_skills(message, session, args):
            from arh.skills.loader import skill_loader
            names = skill_loader.list_skills()
            if not names:
                return "（没有已加载的 skill）"
            lines = [f"**{len(names)} 个已加载 skill**", ""]
            for name in sorted(names):
                skill = skill_loader.get(name)
                desc = skill.description if skill else ""
                # 标记 learned
                tag = ""
                if skill and "learned" in (skill.file_path or ""):
                    tag = " 🧠"
                lines.append(f"  `{name}`{tag} — {desc[:80]}")
            lines.append("")
            lines.append("提示：可在对话中说 \"用 <skill-name> skill 来 ...\" 让 LLM 调用")
            return "\n".join(lines)

        router.register_command("/skills", cmd_skills)

        # /env — 查看 / 重新探测环境
        async def cmd_env(message, session, args):
            from arh.runtime.env_snapshot import get_snapshot, clear_snapshot, probe_environment
            args = args.strip().lower()
            if args == "probe" or args == "refresh":
                clear_snapshot()
                snap = probe_environment(cache_ttl=0)
                return f"✓ 已重新探测环境\n\n{snap.to_prompt_block()}"
            snap = get_snapshot()
            if snap is None:
                return "✗ 环境探测未完成"
            return snap.to_prompt_block()

        router.register_command("/env", cmd_env)

        # /status — 会话详情（session id / 模型 / workspace / 对话轮数）
        async def cmd_status(message, session, args):
            from arh.runtime.session_reflector import get_reflector
            from arh.runtime.permission_mode import get_state as get_perm
            from arh.core.config import get_config
            import os
            cfg = get_config()
            stats = get_reflector()._session_stats.get(session.session_id, {}) or {}
            perm = get_perm(session.session_id)

            lines = [
                "**📊 Session 状态**",
                "",
                f"  Session ID     : `{session.session_id}`",
                f"  Channel        : `{session.channel}`",
                f"  User           : `{session.user_id or '-'}`",
                f"  Conversation   : `{session.conversation_id or '（未创建）'}`",
                f"  Workspace      : `{os.getcwd()}`",
                f"  Permission     : `{perm.mode.value}`",
                "",
                "**🤖 LLM**",
                f"  Provider       : `{cfg.llm.provider}`",
                f"  Model          : `{cfg.llm.model}`",
                f"  Temperature    : `{cfg.llm.temperature}`",
                f"  Max tokens     : `{cfg.llm.max_tokens}`",
                "",
                "**📈 本会话累计**",
                f"  Turns          : {stats.get('turns', 0)}",
                f"  Tool calls     : {stats.get('tool_calls', 0)}",
                f"  Tokens         : {stats.get('tokens', 0):,}",
            ]
            return "\n".join(lines)

        router.register_command("/status", cmd_status)

        # /copy — 复制最后一条 assistant 回复到系统剪贴板
        async def cmd_copy(message, session, args):
            if not session.conversation_id:
                return "✗ 当前没有活跃对话"
            from arh.data.conversation import conversation_manager
            history = conversation_manager.get_history(session.conversation_id, max_turns=200)
            # 可选参数：/copy 2 表示复制倒数第 2 条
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
                return f"✗ 历史中找不到第 {n} 条 assistant 回复"

            # 尝试多种剪贴板工具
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
                return f"✓ 已复制第 {n} 条回复到剪贴板（{len(target)} 字）：\n{preview}…"
            else:
                # 退回到打印全文
                return (
                    f"⚠ 未找到剪贴板工具（xclip/pbcopy/wl-copy/xsel），请安装其一。\n\n"
                    f"--- 第 {n} 条回复全文 ---\n{target}"
                )

        router.register_command("/copy", cmd_copy)

        # ============ 把每个 skill 注册为 /<skill-name> 命令（参考 hermes） ============
        # 用户可以直接 `/arxiv GRPO reinforcement learning` 触发 arxiv skill
        gateway_ref = self.gateway  # 闭包捕获

        def _make_skill_handler(skill_name: str):
            async def handler(message, session, args):
                """把 skill.prompt_template 作为上下文注入，args 作为 user 诉求"""
                from arh.skills.loader import skill_loader
                skill = skill_loader.get(skill_name)
                if skill is None:
                    return f"✗ skill '{skill_name}' 未找到（可能已卸载）"

                user_input = (args or "").strip()
                if not user_input:
                    # 空参数：显示 skill 描述 + 参数说明
                    params_info = ""
                    if skill.parameters:
                        params_info = "\n\n**参数**：\n" + "\n".join(
                            f"- `{k}`: {v.get('description', '')}"
                            f"{' (必需)' if v.get('required') else ''}"
                            for k, v in skill.parameters.items()
                        )
                    return (
                        f"## ⚡ Skill: {skill.name}\n\n"
                        f"{skill.description}\n"
                        f"{params_info}\n\n"
                        f"**用法**：`/{skill_name.replace('_', '-')} <你的请求>`"
                    )

                # 构造 skill 上下文 + 用户诉求 一起发给 agent
                skill_prefix = (
                    f"[SYSTEM: 用户调用了 '{skill.name}' skill。请严格按下面指令工作。]\n\n"
                    f"## Skill: {skill.name}\n"
                    f"{skill.description}\n\n"
                    f"### Skill 详细指令：\n"
                    f"{skill.prompt_template}\n\n"
                    f"---\n\n"
                    f"## 用户的具体请求：\n"
                    f"{user_input}\n"
                )

                # 用一份 UnifiedMessage 走默认流式 runtime
                from arh.gateway.base import UnifiedMessage
                new_msg = UnifiedMessage(
                    channel=getattr(message, "channel", "cli"),
                    user_id=getattr(message, "user_id", "skill_user"),
                    chat_id=getattr(message, "chat_id", "skill_chat"),
                    content=skill_prefix,
                    is_group=getattr(message, "is_group", False),
                )

                if gateway_ref is None or gateway_ref._default_stream_dispatch is None:
                    return "✗ 流式 runtime 未就绪"

                try:
                    from arh.runtime.request import AgentRequest
                    from arh.core.stream_events import TextComplete
                    req = AgentRequest(message=new_msg, session=session)
                    pieces = []
                    async for ev in gateway_ref._default_stream_dispatch(req):
                        if isinstance(ev, TextComplete) and ev.is_final:
                            pieces.append(ev.text)
                    return "\n\n".join(pieces) or "（skill 执行完成，无文本回复）"
                except Exception as e:
                    logger.error(f"skill {skill_name} 执行失败: {e}", exc_info=True)
                    return f"✗ skill '{skill_name}' 执行异常: {e}"

            return handler

        def _register_skill_commands():
            """把每个 skill 注册为 /<skill-name> 命令"""
            from arh.skills.loader import skill_loader
            for skill_name in skill_loader.list_skills():
                cmd = "/" + skill_name.replace("_", "-")
                if cmd in router._command_handlers:
                    continue  # 已有内置同名命令，跳过
                router.register_command(cmd, _make_skill_handler(skill_name))

        _register_skill_commands()
        # 供 SkillExtractor 热加载时重新注册
        self._register_skill_commands_fn = _register_skill_commands

        # ============ 补全 Hermes 风格的高频命令 ============
        self._register_hermes_style_commands(router, runtime)

    def _register_hermes_style_commands(self, router, runtime) -> None:
        """补 14 个 Hermes 常用命令 + 6 个 alias

        分类（参考 hermes /help 输出顺序）：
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

        # ============ Session 类 ============

        # /clear — 清屏 + 新会话（=  ANSI 清屏 + 调用 /new）
        async def cmd_clear(message, session, args):
            # 直接打印 ANSI 清屏（兼容大多数终端）
            import sys
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.flush()
            # 然后调 /new
            new_h = router._command_handlers.get("/new")
            if new_h:
                return await new_h(message, session, args)
            return "✓ 屏幕已清空"

        router.register_command("/clear", cmd_clear)

        # /history — 显示当前会话对话历史（最近 N 条）
        async def cmd_history(message, session, args):
            from arh.data.conversation import conversation_manager
            try:
                n = int(args.strip()) if args.strip() else 20
            except ValueError:
                n = 20
            if not session.conversation_id:
                return "（当前没有活跃对话）"
            history = conversation_manager.get_history(session.conversation_id, max_turns=n)
            if not history:
                return "（对话历史为空）"
            lines = [f"**对话历史**（最近 {len(history)} 条）", ""]
            for i, m in enumerate(history, 1):
                role = m.get("role", "?")
                content = str(m.get("content") or "")[:200]
                emoji = {"user": "👤", "assistant": "🤖", "system": "⚙️"}.get(role, "·")
                lines.append(f"  {i:2d}. {emoji} **{role}**: {content}")
            return "\n".join(lines)

        router.register_command("/history", cmd_history)

        # /save — 把当前会话存为 markdown
        async def cmd_save(message, session, args):
            from arh.data.conversation import conversation_manager
            from arh.core.paths import get_data_dir
            if not session.conversation_id:
                return "（当前没有活跃对话）"
            history = conversation_manager.get_history(session.conversation_id, max_turns=500)
            if not history:
                return "（对话为空，无可保存）"

            output = args.strip()
            if not output:
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                save_dir = get_data_dir() / "saved_conversations"
                save_dir.mkdir(parents=True, exist_ok=True)
                output = str(save_dir / f"conversation_{ts}.md")

            # 渲染为 markdown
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
                return f"✓ 已保存对话到：`{output}`（{len(history)} 条消息）"
            except Exception as e:
                return f"✗ 保存失败：{e}"

        router.register_command("/save", cmd_save)

        # /title — 重命名当前 conversation
        async def cmd_title(message, session, args):
            args = args.strip()
            if not args:
                return "用法：`/title <新标题>`"
            from arh.data.conversation import conversation_manager
            if not session.conversation_id:
                return "（当前没有活跃对话；先发个消息创建一个）"
            conv = conversation_manager._get_conversation(session.conversation_id)
            if not conv:
                return "✗ 找不到当前 conversation"
            old = conv.title
            conv.title = args[:200]
            conversation_manager._save_conversation(conv)
            conversation_manager._conv_cache[session.conversation_id] = conv
            return f"✓ 已重命名：`{old or '(未命名)'}` → `{conv.title}`"

        router.register_command("/title", cmd_title)

        # /branch — 分支会话（基于当前历史 fork 一个新 conversation 继续）
        async def cmd_branch(message, session, args):
            from arh.data.conversation import conversation_manager
            if not session.conversation_id:
                return "（当前没有活跃对话）"
            old_history = conversation_manager.get_history(session.conversation_id, max_turns=500)
            new_title = args.strip() or f"branch-{datetime.now().strftime('%H%M%S')}"
            new_conv_id = conversation_manager.new_conversation(
                session.user_id or "_default",
                title=new_title,
            )
            # 复制历史
            new_conv = conversation_manager._get_conversation(new_conv_id)
            if new_conv:
                new_conv.history = list(old_history)
                conversation_manager._save_conversation(new_conv)
                conversation_manager._conv_cache[new_conv_id] = new_conv
            old_id = session.conversation_id
            session.conversation_id = new_conv_id
            return (
                f"✓ 已分支：从 `{old_id[:8]}...` fork 出 `{new_conv_id[:8]}...`（{len(old_history)} 条历史）\n"
                f"  当前会话已切到新分支，旧分支保留。用 `/title` 重命名。"
            )

        router.register_command("/branch", cmd_branch)
        router.register_command("/fork", cmd_branch)  # alias

        # /background <prompt> — 后台执行（fire-and-forget，结果写到 sessions/）
        async def cmd_background(message, session, args):
            args = args.strip()
            if not args:
                return "用法：`/background <prompt>` —— 后台执行任务，不阻塞当前会话"
            # 用一个 asyncio task 异步跑 dispatch；结果写入 data/background_results/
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

            gateway_disp = self.gateway._default_stream_dispatch if self.gateway else None
            if gateway_disp is None:
                return "✗ 流式 runtime 未就绪"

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
                    text = "\n\n".join(pieces) or "（无文本回复）"
                except Exception as e:
                    text = f"✗ 后台任务异常: {e}"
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
                f"✓ 已派发后台任务 `{bg_id}`\n"
                f"  完成后结果将写入 `{output_file}`\n"
                f"  用 `cat {output_file}` 查看，或 `/agents` 看活跃任务"
            )

        router.register_command("/background", cmd_background)
        router.register_command("/bg", cmd_background)  # alias

        # /q (queue alias)
        if "/queue" in router._command_handlers:
            router.register_command("/q", router._command_handlers["/queue"])

        # /agents (tasks alias)
        if "/tasks" in router._command_handlers:
            router.register_command("/agents", router._command_handlers["/tasks"])

        # /snap (backup alias 暂时只指向 /tasks 提示，因为真正的 snapshot 需要 CLI 子命令)
        async def cmd_snap(message, session, args):
            return (
                "💡 完整 snapshot 请用 CLI：`arh backup`（在 ARH 进程外运行）\n"
                "  当前会话快照：`/checkpoints` 看任务级 checkpoint"
            )

        router.register_command("/snap", cmd_snap)
        router.register_command("/snapshot", cmd_snap)

        # ============ Info 类 ============

        # /profile — 显示 ARH_HOME / 当前 profile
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

        # /platforms — 显示 gateway 通道状态
        async def cmd_platforms(message, session, args):
            if self.gateway is None:
                return "✗ Gateway 未启动"
            lines = ["**📡 通道状态**", ""]
            for ch, adapter in self.gateway.adapters.items():
                status = getattr(adapter, "_status", "?")
                cap = adapter.capabilities
                streaming = "✓" if cap.streaming else "✗"
                markdown = "✓" if cap.markdown else "✗"
                lines.append(f"  **{ch}**  status={status}  streaming={streaming}  markdown={markdown}")
            api_url = f"http://{self.gateway.config.gateway.host}:{self.gateway.config.gateway.port}"
            lines.append("")
            lines.append(f"  API: `{api_url}`")
            return "\n".join(lines)

        router.register_command("/platforms", cmd_platforms)
        router.register_command("/gateway", cmd_platforms)  # alias

        # /debug — 生成调试报告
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
                f"**最近 30 条日志**：\n```\n{log_tail or '(无)'}\n```\n\n"
                f"完整日志: `{get_arh_log_path()}`"
            )

        router.register_command("/debug", cmd_debug)

        # ============ Configuration 类 ============

        # /config — 等价于 /llm show 但更直观
        async def cmd_config(message, session, args):
            from arh.core.config import get_config
            from arh.core.paths import get_config_path
            args = args.strip()
            if args == "edit":
                return (
                    "💡 在 ARH 进程外运行：`arh config edit` 即可用 $EDITOR 打开 config.yaml\n"
                    f"  路径：`{get_config_path()}`"
                )
            cfg = get_config()
            lines = [
                "**📋 当前配置**",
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
                f"路径：`{get_config_path()}`",
                "",
                "提示：`arh config edit` 编辑；`/llm set key=value` 临时覆盖；`/model <name>` 切模型",
            ]
            return "\n".join(lines)

        router.register_command("/config", cmd_config)

        # /model <name> — 切换模型（hermes 风格，基于 switch_model 管道）
        # 支持：
        #   /model                          — 显示当前模型 + 用法
        #   /model list [provider]          — 列出可用 provider/模型
        #   /model search <keyword>         — 模糊搜索模型
        #   /model <id>                     — 切换到指定模型
        #   /model <alias>                  — 别名切换（如 sonnet/gpt4o/deepseek-r1）
        #   /model <id> --global            — 切换并持久化到 config.yaml
        #   /model <id> --provider <p>      — 同时切 provider
        #   /model <id> --base-url <url>    — 指定 base_url
        #   /model <id> --api-key <key>     — 指定 api_key
        #   /model refresh                  — 强制刷新目录缓存
        async def cmd_model(message, session, args):
            from arh.llm.model_switch import (
                switch_model, parse_model_flags,
                list_models, search_models_cmd,
            )
            from arh.core.config import get_config

            raw = (args or "").strip()

            # 空参数 → 显示当前 + 用法
            if not raw:
                try:
                    cfg = get_config()
                    current = f"{cfg.llm.provider}/{cfg.llm.model}"
                except Exception:
                    current = "unknown"

                # 显示 active provider（如果通过 swap_provider 切换过）
                if runtime and runtime.active_provider_id:
                    current = f"{runtime.active_provider_id}/{runtime.active_model_id or cfg.llm.model}"

                return (
                    f"**当前模型**：`{current}`\n\n"
                    "**用法**：\n"
                    "  `/model <alias>`               — 别名切换（如 sonnet, gpt4o）\n"
                    "  `/model <id>`                  — 切换到指定模型\n"
                    "  `/model <id> --global`         — 切换并写回 config.yaml\n"
                    "  `/model <id> --provider <prov>` — 指定 provider\n"
                    "  `/model <id> --base-url <url>`  — 指定 base_url\n"
                    "  `/model <id> --api-key <key>`   — 指定 api_key\n"
                    "  `/model list [provider]`        — 列出可用 provider/模型\n"
                    "  `/model search <keyword>`       — 模糊搜索模型\n"
                    "  `/model refresh`                — 强制刷新目录缓存\n\n"
                    "**别名示例**：\n"
                    "  `/model sonnet`       → anthropic/claude-sonnet-4\n"
                    "  `/model gpt4o`       → openai/gpt-4o\n"
                    "  `/model deepseek-r1` → deepseek/deepseek-reasoner\n"
                    "  `/model o3`          → openai/o3\n\n"
                    "**完整 ID 示例**：\n"
                    "  `/model openrouter/deepseek-r1` — 聚合器/模型格式\n"
                    "  `/model qwen-max --provider qwen`"
                )

            # --- 解析 flags ---
            model_input, explicit_provider, explicit_base_url, explicit_api_key, is_global = \
                parse_model_flags(raw)
            subcmd = model_input.split()[0] if model_input else ""

            # --- 子命令 ---
            if subcmd == "refresh":
                # 刷新 models.dev + OpenRouter 缓存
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
                return f"已刷新模型目录（{count} 个模型）"

            if subcmd in ("list", "ls"):
                prov = model_input.split()[1] if len(model_input.split()) >= 2 else ""
                return list_models(provider=prov)

            if subcmd == "search":
                key = " ".join(model_input.split()[1:]) if len(model_input.split()) >= 2 else ""
                if not key:
                    return "用法：`/model search <keyword>` 例：`/model search kimi`"
                return search_models_cmd(key)

            if subcmd == "show":
                from arh.llm.provider_registry import provider_registry
                lines = ["**已注册 providers**："]
                for p in provider_registry.list_all():
                    lines.append(f"  {p.to_summary()}")
                return "\n".join(lines)

            # --- 切换模型（调用 switch_model 管道）---
            result = await switch_model(
                target=model_input,
                provider=explicit_provider,
                base_url=explicit_base_url,
                api_key=explicit_api_key,
                persist=is_global,
                runtime=runtime,
            )

            if not result.success:
                return f"切换失败：{result.error}"

            # 构建用户友好的输出
            lines = [f"已切换模型：`{result.provider_id}/{result.model_id}`"]

            # 从目录补充信息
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
                        "  WARNING: 此模型不支持 tool-calling，Agent 功能可能不可用"
                    )

            if result.resolved_via_alias:
                lines.append(f"  别名解析: {result.resolved_via_alias} -> {result.provider_id}/{result.model_id}")
            if result.provider_changed:
                lines.append(f"  Provider 已切换")
            if result.transport == "anthropic_messages":
                lines.append(f"  Transport: anthropic_messages")

            persist_msg = "(session only -- 加 --global 持久化)"
            if is_global:
                persist_msg = "已写入 config.yaml (--global)"
            lines.append(f"  {persist_msg}")

            return "\n".join(lines)

        router.register_command("/model", cmd_model)
        router.register_command("/provider", cmd_model)  # alias

        # /verbose — 切换工具进度详细度
        # 实现：通过 ARH_VERBOSE_TOOLS 环境变量影响 renderer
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
                    return f"✗ 未知 verbose 级别：{new}（可选: {', '.join(cycle)}）"
            _os.environ["ARH_VERBOSE_TOOLS"] = new
            return f"✓ 工具进度详细度: `{current}` → `{new}`（重启后失效，持久化用 config 设置）"

        router.register_command("/verbose", cmd_verbose)

        # /yolo — alias to /mode yolo
        async def cmd_yolo(message, session, args):
            mode_h = router._command_handlers.get("/mode")
            if mode_h:
                return await mode_h(message, session, "yolo")
            return "✗ /mode 命令未注册"

        router.register_command("/yolo", cmd_yolo)

        # ============ Tools & Skills 类 ============

        # /tools — 列出可用工具 / 启用 / 禁用
        async def cmd_tools(message, session, args):
            from arh.tools.registry import tool_registry
            # 确保已 auto_discover
            if not tool_registry.list_tools():
                tool_registry.auto_discover()
            args = args.strip().split(maxsplit=1)
            sub = args[0] if args else "list"

            if sub == "list":
                names = sorted(tool_registry.list_tools())
                lines = [f"**🛠 可用工具**（{len(names)} 个）", ""]
                for n in names:
                    t = tool_registry.get_tool(n)
                    if t is None:
                        continue
                    is_ro = "🔍" if t.is_read_only() else "📝"
                    desc = t.get_description()[:60] if hasattr(t, 'get_description') else ""
                    lines.append(f"  {is_ro} `{n:<22}` {desc}")
                lines.append("")
                lines.append("说明: 🔍 = 只读  📝 = 写入（受权限模式约束）")
                return "\n".join(lines)
            return "用法: `/tools list`（启用/禁用待实现）"

        router.register_command("/tools", cmd_tools)
        router.register_command("/toolsets", cmd_tools)  # alias

        # /cron — 定时任务（已有 scheduler，加查看入口）
        async def cmd_cron(message, session, args):
            try:
                from arh.core.scheduler import scheduler
                jobs = scheduler.get_jobs() if hasattr(scheduler, 'get_jobs') else []
            except Exception as e:
                return f"✗ 调度器不可用：{e}"
            if not jobs:
                return "（当前没有定时任务）"
            lines = [f"**⏰ 定时任务**（{len(jobs)} 个）", ""]
            for j in jobs:
                next_run = getattr(j, 'next_run_time', '?')
                lines.append(f"  - `{j.id}` next: {next_run}")
            return "\n".join(lines)

        router.register_command("/cron", cmd_cron)

        # /reload — 重新加载 .env
        async def cmd_reload(message, session, args):
            from arh.core.paths import get_env_path
            from arh.core.config import _load_env_file
            env_path = get_env_path()
            if not env_path.exists():
                return f"（{env_path} 不存在）"
            _load_env_file(env_path)
            return f"✓ 已重新加载 `{env_path}`（注意：不会重启已有 LLM provider）"

        router.register_command("/reload", cmd_reload)

        # /plugins — 列出已加载插件
        async def cmd_plugins(message, session, args):
            try:
                from arh.core.plugin import plugin_loader
                names = list(plugin_loader.plugins.keys())
            except Exception as e:
                return f"✗ 插件系统不可用：{e}"
            if not names:
                return "（无插件）"
            lines = [f"**🔌 插件**（{len(names)} 个）", ""]
            for n in names:
                p = plugin_loader.plugins.get(n)
                version = getattr(p, 'version', '?')
                lines.append(f"  - `{n}` v{version}")
            return "\n".join(lines)

        router.register_command("/plugins", cmd_plugins)

        # ============ Exit 类 ============
        # /exit 是 CLI 内部处理（adapter）；router 加一个别名让 /help 显示
        async def cmd_exit(message, session, args):
            return (
                "💡 退出请按 Ctrl+D 或输入 `/quit`（CLI 内部处理）。\n"
                "  这个命令只在帮助列表里出现，本身不退出。"
            )

        router.register_command("/exit", cmd_exit)

    # ---- 配置辅助 ----

    def _register_crawlers(self, config) -> None:
        """注册爬虫到调度器"""
        from arh.crawler.scheduler import crawl_scheduler

        enabled = config.crawler.enabled_platforms
        keywords = config.crawler.keywords
        incremental = config.crawler.incremental

        if "arxiv" in enabled:
            from arh.crawler.arxiv.crawler import ArxivCrawler
            crawl_scheduler.register(ArxivCrawler(config={
                "keywords": keywords,
                "incremental": incremental,
                "max_results": 20,
            }))

        if "huggingface" in enabled:
            from arh.crawler.huggingface.crawler import HuggingFaceCrawler
            crawl_scheduler.register(HuggingFaceCrawler(config={
                "keywords": keywords,
                "incremental": incremental,
                "days_back": 3,
                "per_day_limit": 20,
            }))

        if "github" in enabled:
            from arh.crawler.github.crawler import GithubTrendingCrawler
            crawl_scheduler.register(GithubTrendingCrawler(config={
                "keywords": keywords,
                "incremental": incremental,
                "since": "daily",
                "languages": ["python"],
            }))

        if "openreview" in enabled:
            from arh.crawler.openreview.crawler import OpenReviewCrawler
            crawl_scheduler.register(OpenReviewCrawler(config={
                "keywords": keywords,
                "incremental": incremental,
                "venues": [
                    "ICLR.cc/2025/Conference",
                    "NeurIPS.cc/2025/Conference",
                    "ICML.cc/2025/Conference",
                ],
                "status": "accepted",
                "per_venue_limit": 50,
            }))
