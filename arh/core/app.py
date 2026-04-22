"""
ARH 应用主类

统筹所有模块的初始化、启动和停止，
参考 AstrBot 的 CoreLifecycle 和 OpenClaw 的 Gateway 架构。

核心改进：
- 使用 Pipeline 处理消息（参考 AstrBot 洋葱模型）
- 集成记忆系统（参考 Claude Code 双层记忆）
- 支持 UnifiedMessage 统一消息格式
- 适配器使用组合式接口
"""

import asyncio
from typing import Any, Dict, List, Optional

from arh.core.config import get_config, reset_config
from arh.core.logger import setup_logger, get_logger
from arh.core.plugin import plugin_loader
from arh.core.scheduler import scheduler
from arh.core.events import event_bus
from arh.core.pipeline import Pipeline, PipelineEvent, RespondStage, create_default_pipeline, create_full_pipeline
from arh.gateway.registry import adapter_registry
from arh.gateway.base import BaseAdapter, UnifiedMessage, OutboundMixin
from arh.interaction.context import context_manager
from arh.interaction.memory import memory_manager
from arh.llm.registry import llm_registry


class ARHApp:
    """ARH 应用主类"""

    def __init__(self, config_path: str = "config.yaml"):
        self.config_path = config_path
        self.adapters: Dict[str, BaseAdapter] = {}
        self._running = False
        self._db = None
        self._cache = None
        self._api_server = None
        self._pipeline: Optional[Pipeline] = None
        self._conversation_manager = None
        self._persona_manager = None

    async def init(self) -> None:
        """初始化应用"""
        # 1. 加载配置
        config = get_config(self.config_path)
        level = 10 if config.debug else 20
        setup_logger(level=level)
        logger = get_logger("arh")

        logger.info("=" * 50)
        logger.info("ARH - AI Research Helper 初始化中...")
        logger.info("=" * 50)

        # 2. 初始化数据库
        try:
            from arh.data.database import DatabaseManager
            self._db = DatabaseManager(config.database.model_dump())
            self._db.create_tables()
            # SQLite WAL 模式优化（参考 AstrBot）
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

        # 3. 初始化缓存
        try:
            from arh.data.cache import CacheManager
            self._cache = CacheManager(config.redis.model_dump())
            await self._cache.init()
        except Exception as e:
            logger.warning(f"缓存初始化失败: {e}")

        # 4. 初始化记忆系统（参考 Claude Code）
        try:
            memory_manager.persistent.memory_dir = config.memory.dir
            memory_manager.init()
            logger.info(f"记忆系统初始化完成: {config.memory.dir}")
        except Exception as e:
            logger.warning(f"记忆系统初始化失败: {e}")

        # 5. 注册 LLM 提供商
        llm_registry.auto_discover()
        logger.info(f"LLM 提供商: {llm_registry.list_providers()}")

        # 6. 注册适配器
        adapter_registry.auto_discover()
        logger.info(f"消息通道: {adapter_registry.list_channels()}")

        # 7. 初始化启用的适配器
        for channel in config.gateway.enabled_channels:
            adapter_cls = adapter_registry.get(channel)
            if adapter_cls is None:
                logger.warning(f"通道适配器未找到: {channel}")
                continue

            channel_config = self._get_channel_config(channel)
            try:
                adapter = adapter_cls(channel_config)
                await adapter.init()
                adapter.register_message_callback(self._on_message)
                self.adapters[channel] = adapter
                logger.info(f"适配器初始化成功: {channel}")
            except Exception as e:
                logger.error(f"适配器初始化失败: {channel}, 错误: {e}")

        # 8. 加载插件
        await plugin_loader.load_plugins()
        logger.info(f"已加载插件: {list(plugin_loader.plugins.keys())}")

        # 8.5 注册爬虫
        from arh.crawler.scheduler import crawl_scheduler
        self._register_crawlers(config)
        logger.info(f"已注册爬虫: {list(crawl_scheduler._crawlers.keys())}")

        # 8.6 初始化 ConversationManager
        from arh.data.conversation import conversation_manager
        conversation_manager._db = self._db
        self._conversation_manager = conversation_manager
        logger.info("ConversationManager 初始化完成")

        # 8.7 初始化 PersonaManager
        from arh.interaction.persona import persona_manager
        persona_manager._db = self._db
        persona_manager.init()
        self._persona_manager = persona_manager
        logger.info("PersonaManager 初始化完成")

        # 9. 构建 Pipeline（10 阶段，参考 AstrBot 洋葱模型）
        self._pipeline = create_full_pipeline(
            adapters=self.adapters,
            interaction_config=config.interaction,
        )
        logger.info("消息处理 Pipeline 构建完成（10 阶段）")

        # 10. 启动定时任务调度器
        scheduler.start()

        logger.info("ARH 初始化完成！")

    async def start(self) -> None:
        """启动应用"""
        if self._running:
            logger = get_logger("arh")
            logger.warning("ARH 已处于运行状态")
            return

        self._running = True
        logger = get_logger("arh")
        config = get_config()
        logger.info("ARH 启动中...")

        tasks = []

        # 启动 FastAPI API 服务
        try:
            from arh.gateway.api import create_app
            import uvicorn

            api_app = create_app()
            host = config.gateway.host
            port = config.gateway.port
            config_obj = uvicorn.Config(api_app, host=host, port=port, log_level="info")
            self._api_server = uvicorn.Server(config_obj)
            tasks.append(asyncio.create_task(self._api_server.serve()))
            logger.info(f"API 服务启动: http://{host}:{port}")
        except ImportError:
            logger.warning("uvicorn 未安装，API 服务未启动。安装: pip install uvicorn")
        except Exception as e:
            logger.error(f"API 服务启动失败: {e}")

        # 启动所有适配器监听（参考 AstrBot 的 PlatformManager）
        for name, adapter in self.adapters.items():
            logger.info(f"启动通道: {name}")
            tasks.append(asyncio.create_task(self._run_adapter(name, adapter)))

        if not tasks:
            logger.warning("没有可用的服务通道")

        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_adapter(self, name: str, adapter: BaseAdapter) -> None:
        """运行适配器"""
        try:
            await adapter.start_listening()
        except Exception as e:
            logger = get_logger("arh")
            logger.error(f"通道 {name} 运行出错: {e}")

    async def stop(self) -> None:
        """停止应用"""
        if not self._running:
            return

        self._running = False
        logger = get_logger("arh")
        logger.info("ARH 停止中...")

        # 停止 API 服务
        if self._api_server:
            self._api_server.should_exit = True

        # 停止适配器
        for name, adapter in self.adapters.items():
            try:
                await adapter.stop_listening()
            except Exception as e:
                logger.error(f"停止通道 {name} 失败: {e}")

        # 卸载插件
        await plugin_loader.unload_all()

        # 停止调度器
        scheduler.shutdown()

        # 关闭缓存
        if self._cache:
            await self._cache.close()

        logger.info("ARH 已停止")

    async def _on_message(self, message: Any) -> Optional[str]:
        """消息处理回调（通过 Pipeline）"""
        logger = get_logger("arh")

        # 统一消息格式
        if isinstance(message, UnifiedMessage):
            unified = message
        else:
            # 兼容旧的 dict 格式
            unified = UnifiedMessage(
                channel=message.get("channel", "cli"),
                user_id=message.get("user_id", "unknown"),
                chat_id=message.get("chat_id", ""),
                content=message.get("content", ""),
                raw=message if isinstance(message, dict) else {},
                is_group=message.get("is_group", False),
                timestamp=message.get("timestamp", 0),
            )

        logger.info(f"收到消息 [{unified.channel}] {unified.user_id}: {unified.content[:100]}")

        # 通过 Pipeline 处理（上下文更新由 LLMChatStage 统一管理）
        event = PipelineEvent(message=unified)
        if self._pipeline:
            result = await self._pipeline.execute(event)
            reply = result.reply
        else:
            reply = "Pipeline 未初始化"

        return reply

    def _get_channel_config(self, channel: str) -> Dict[str, Any]:
        """获取通道配置"""
        config = get_config()
        config_map = {
            "telegram": config.telegram.model_dump(),
            "feishu": config.feishu.model_dump(),
            "wechat": config.wechat.model_dump(),
            "cli": {},
        }
        return config_map.get(channel, {})

    def _register_crawlers(self, config) -> None:
        """注册爬虫到调度器"""
        from arh.crawler.scheduler import crawl_scheduler

        enabled = config.crawler.enabled_platforms
        keywords = config.crawler.keywords
        incremental = config.crawler.incremental

        # Arxiv
        if "arxiv" in enabled:
            from arh.crawler.arxiv.crawler import ArxivCrawler
            crawl_scheduler.register(ArxivCrawler(config={
                "keywords": keywords,
                "incremental": incremental,
                "max_results": 20,
            }))

        # HuggingFace
        if "huggingface" in enabled:
            from arh.crawler.huggingface.crawler import HuggingFaceCrawler
            crawl_scheduler.register(HuggingFaceCrawler(config={
                "keywords": keywords,
                "incremental": incremental,
                "days_back": 3,
                "per_day_limit": 20,
            }))

        # GitHub Trending
        if "github" in enabled:
            from arh.crawler.github.crawler import GithubTrendingCrawler
            crawl_scheduler.register(GithubTrendingCrawler(config={
                "keywords": keywords,
                "incremental": incremental,
                "since": "daily",
                "languages": ["python"],
            }))

        # OpenReview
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
