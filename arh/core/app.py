"""
ARH 应用主class

参考 OpenClaw 's Hub-Spoke 架构：
- App 变薄，只负责「loadconfig → initialization子system → 装配 Gateway + Runtime → start」
- Gateway：中心化控制面（通道管理、会话、路由、安全）
- AgentRuntime：Agent run时（dispatch_stream 主入口 + ToolRegistry + SubAgent）
- Skill：声明式task模板（.md + YAML frontmatter）

生命周期：
1. init(): config → database/cache/记忆/LLM/Plugin/Crawler/Conversation/Persona/Skills
           → Gateway → AgentRuntime
2. start(): Gateway.start()  —— 阻塞，直tostop
3. stop(): Gateway.stop() + 各componentclose
"""

from typing import Any, Dict, Optional

from arh.core.config import get_config
from arh.core.logger import setup_logger, get_logger
from arh.core.plugin import plugin_loader
from arh.core.scheduler import scheduler
from arh.gateway.gateway import Gateway
from arh.runtime import AgentRuntime, create_default_runtime


def _persist_config_value(dotted_key: str, value: object) -> None:
    """持久化 config.yaml 's某个 key（support 'llm.model' 这种点分path）

    用于 /model --global：把模型选择写回disk，下次start默认使用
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
    """ARH 应用主class

    职责缩减：只做start/stop协调。消息路由、会话、鉴权交给 Gateway。
    """

    def __init__(self, config_path: str = "config.yaml"):
        self.config_path = config_path
        self._running = False

        # 子system
        self._db = None
        self._cache = None
        self._conversation_manager = None
        self._persona_manager = None

        # Gateway + Runtime（in init 中create）
        self.gateway: Optional[Gateway] = None
        self.runtime: Optional[AgentRuntime] = None

        # ServiceContainer：Phase 2 引入's IoC 骨架
        # when前包装现有's 15 个global单例；后续 Phase call方optional用 container.get(name)
        # 取代 from xxx import singleton
        from arh.core.services import get_default_container
        self.services = get_default_container()

    async def init(self) -> None:
        """initialization应用"""
        # 1. loadconfig & log
        config = get_config(self.config_path)
        level = 10 if config.debug else 20
        # 用 hermes 风格's setup_logging（多file分离 + Rotating + 默认无 console）
        from arh.core.logger import setup_logging
        setup_logging(log_level=level, mode="cli")
        logger = get_logger("arh")
        logger.info("=" * 50)
        logger.info("ARH - AI Research Helper initialization中...")
        logger.info("=" * 50)

        # 1.5 Detect & warn about legacy repo-local mode.
        # When the cwd contains data/arh.db (left over from older versions or
        # `git clone`'d snapshots), ARH treats the cwd as ARH_HOME — meaning
        # ~/.arh/.env will NOT be loaded. This silently breaks fresh setups.
        try:
            from arh.core.paths import is_legacy_mode, get_arh_home
            if is_legacy_mode():
                home = get_arh_home()
                logger.warning("=" * 60)
                logger.warning(
                    "Detected legacy repo-local mode: ARH_HOME=%s",
                    home,
                )
                logger.warning(
                    "  -> ~/.arh/.env and ~/.arh/config.yaml will NOT be loaded."
                )
                logger.warning(
                    "  -> If this is unintentional, run `arh migrate-home` "
                    "to move data to ~/.arh, OR set `export ARH_HOME=~/.arh` "
                    "to override."
                )
                logger.warning("=" * 60)
        except Exception:
            pass

        # 2. database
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
            logger.info("databaseinitializationcomplete")
        except Exception as e:
            logger.error(f"databaseinitializationfailed: {e}")

        # 3. cache
        try:
            from arh.data.cache import CacheManager
            self._cache = CacheManager(config.redis.model_dump())
            await self._cache.init()
        except Exception as e:
            logger.warning(f"cacheinitializationfailed: {e}")

        # 4. 记忆system
        try:
            from arh.interaction.memory import memory_manager
            memory_manager.persistent.memory_dir = config.memory.dir
            memory_manager.init()
            logger.info(f"记忆systeminitializationcomplete: {config.memory.dir}")

            # Phase L: initialization memory_index 用于 BM25 召回
            from arh.interaction.memory_index import memory_index
            memory_index.init(config.memory.dir)
            logger.info("MemoryIndex (BM25) initializationcomplete")
        except Exception as e:
            logger.warning(f"记忆systeminitializationfailed: {e}")

        # 5. LLM Providers
        from arh.llm.registry import llm_registry
        llm_registry.auto_discover()
        logger.info(f"LLM 提供商: {llm_registry.list_providers()}")

        # 5.5 Phase M: Provider 健康探测 + run时覆盖
        try:
            from arh.llm.provider_registry import provider_registry
            from arh.llm.runtime_override import get_runtime_override

            for provider_name in llm_registry.list_providers():
                # 对主 provider：传入实际config's base_url + api_key + model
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
            # async探测（fire and forget，not阻塞initialization）
            import asyncio
            asyncio.create_task(provider_registry.probe_all())

            # loadrun时覆盖config
            override = get_runtime_override()
            if override.overrides:
                logger.info(f"[RuntimeOverride] 活跃: {list(override.overrides.keys())}")
        except Exception as e:
            logger.warning(f"Provider 探测/run时覆盖initializationfailed: {e}")

        # 6. 插件
        await plugin_loader.load_plugins()
        logger.info(f"已load插件: {list(plugin_loader.plugins.keys())}")

        # 7. 爬虫
        from arh.crawler.scheduler import crawl_scheduler
        self._register_crawlers(config)
        logger.info(f"已注册爬虫: {list(crawl_scheduler._crawlers.keys())}")

        # 8. ConversationManager
        from arh.data.conversation import conversation_manager
        conversation_manager._db = self._db
        self._conversation_manager = conversation_manager
        logger.info("ConversationManager initializationcomplete")

        # 9. PersonaManager
        from arh.interaction.persona import persona_manager
        persona_manager._db = self._db
        persona_manager.init()
        self._persona_manager = persona_manager
        logger.info("PersonaManager initializationcomplete")

        # 9.5 load内置 Skills
        try:
            from arh.skills.loader import skill_loader
            count = skill_loader.load_builtin()
            # 额外load L3 学来's skill（arh/skills/learned/ or ~/.arh/skills/learned/）
            try:
                from arh.runtime.skill_extractor import get_extractor
                ex = get_extractor()
                learned = ex.load_learned_skills(skill_loader)
                if learned > 0:
                    logger.info(f"已load {learned} 个 learned Skill（L3 自动提取）")
            except Exception as e:
                logger.debug(f"learned skills loadfailed: {e}")
            # load用户自定义 skill directory（~/.arh/skills/）
            try:
                from arh.core.paths import get_skills_user_dir
                user_skills_dir = get_skills_user_dir()
                # 避免duplicate扫 learned（已由 skill_extractor process）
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
                    logger.info(f"已load {user_count} 个用户自定义 Skill（{user_skills_dir}）")
            except Exception as e:
                logger.debug(f"user skills loadfailed: {e}")
            logger.info(f"已load {count} 个内置 Skill: {skill_loader.list_skills()}")
        except Exception as e:
            logger.warning(f"Skill loadfailed: {e}")

        # 9.6 start时探测环境（python 解释器、可用 ML 包、git status）
        # 之后注入to system prompt，避免 LLM 反复试探
        try:
            from arh.runtime.env_snapshot import probe_environment
            snap = probe_environment()
            logger.info(
                f"[EnvSnapshot] python={snap.python_executable}, "
                f"pkgs={[p['name'] for p in snap.available_packages]}"
            )
        except Exception as e:
            logger.warning(f"环境探测failed: {e}")

        # 10. 构建 Gateway
        self.gateway = Gateway(config=config, conversation_manager=self._conversation_manager)
        await self.gateway.init()

        # 11. 构建默认 AgentRuntime（dispatch_stream isunique引擎）
        self.runtime = create_default_runtime(
            adapters=self.gateway.adapters,
            interaction_config=config.interaction,
            max_turns=getattr(config.llm, "max_tool_turns", 30),
        )
        self.gateway.set_default_runtime(self.runtime.dispatch)
        self.gateway.set_default_stream_runtime(self.runtime.dispatch_stream)
        logger.info(f"AgentRuntime 构建complete: id={self.runtime.runtime_id} (流式interface已enable)")

        # 11.1 ServiceContainer 登记：所有global单例都已initialization完毕
        # 后续 Phase 's代码可以from container 取，绕开"from xxx import singleton"硬encoding
        try:
            from arh.core.services import register_default_singletons
            register_default_singletons(self.services)
            # 把 db / cache / runtime / gateway 也登记进去（这些notismodule级单例）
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
            logger.warning(f"ServiceContainer 登记failed（not影响主流程）: {e}")

        # 11.5 注册审批回调（CLI 优先，not则 fallback to自动拒绝）
        try:
            from arh.runtime import approval_gate
            if "cli" in self.gateway.adapters:
                from arh.gateway.cli.adapter import cli_approval_callback
                approval_gate.set_approval_callback(cli_approval_callback)
                logger.info("已注册 CLI 审批回调")
        except Exception as e:
            logger.warning(f"审批回调注册failed: {e}")

        # 11.7 注册 Skill 提取审批回调
        try:
            if "cli" in self.gateway.adapters:
                from arh.gateway.cli.adapter import cli_skill_approval_callback
                self.runtime.set_skill_approval_callback(cli_skill_approval_callback)
                logger.info("已注册 CLI Skill 审批回调")
        except Exception as e:
            logger.debug(f"Skill 审批回调注册failed（将自动通ed）: {e}")

        # 11.6 注册 Gateway commandprocess器（/resume / /tasks / /checkpoints）
        self._register_gateway_commands()

        # 12. 定时task
        scheduler.start()

        logger.info("ARH initialization complete!")

    async def start(self) -> None:
        """start应用"""
        if self._running:
            get_logger("arh").warning("ARH 已处于runstatus")
            return
        self._running = True
        logger = get_logger("arh")
        logger.info("ARH start中...")

        if self.gateway is None:
            logger.error("Gateway 未initialization")
            return

        await self.gateway.start()

    async def stop(self) -> None:
        """stop应用"""
        if not self._running:
            return
        self._running = False
        logger = get_logger("arh")
        logger.info("ARH stop中...")

        if self.gateway:
            await self.gateway.stop()

        await plugin_loader.unload_all()
        scheduler.shutdown()

        # close后台process管理器
        try:
            from arh.runtime.process_manager import process_manager
            await process_manager.shutdown()
        except Exception as e:
            logger.warning(f"ProcessManager closefailed: {e}")

        if self._cache:
            await self._cache.close()

        # 清None Provider cache（release httpx Client connect池）
        try:
            from arh.llm.provider_cache import invalidate as invalidate_provider_cache
            invalidate_provider_cache()
        except Exception:
            pass

        logger.info("ARH 已stop")

    # ---- Gateway commandprocess器 ----

    def _register_gateway_commands(self) -> None:
        """注册 / 前缀's快捷commandto Gateway router

        实际实现拆to arh/gateway/cli/commands.py（Phase 4 重构），
        这里仅做一row委派call，便于测试 mock and未来扩展。
        """
        if self.gateway is None or self.runtime is None:
            return
        from arh.gateway.cli.commands import register_all_commands
        register_all_commands(self, self.gateway.router, self.runtime)

    # ---- config辅助 ----

    def _register_crawlers(self, config) -> None:
        """注册爬虫to调度器"""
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
