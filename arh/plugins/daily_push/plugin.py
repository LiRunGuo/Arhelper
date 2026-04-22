"""
每日推送插件

每日定时推送 AI 领域热点信息。
"""

from typing import Any, Dict, Optional

from arh.core.plugin import BasePlugin
from arh.core.scheduler import scheduler


class DailyPushPlugin(BasePlugin):
    name = "daily_push"
    description = "每日推送插件，定时推送 AI 领域热点"
    author = "ARH Contributors"
    version = "1.0.0"

    async def on_load(self) -> None:
        from arh.core.logger import get_logger
        logger = get_logger(__name__)
        logger.info(f"每日推送插件 v{self.version} 已加载")

        # 注册每日定时任务（每天 8:00）
        scheduler.add_cron_job(
            self._daily_push,
            job_id="daily_push",
            hour=8,
            minute=0,
        )

    async def on_unload(self) -> None:
        from arh.core.logger import get_logger
        logger = get_logger(__name__)
        scheduler.remove_job("daily_push")
        logger.info(f"每日推送插件 v{self.version} 已卸载")

    async def on_message(self, message: Dict[str, Any]) -> Optional[str]:
        from arh.interaction.nlu import Intent, get_nlu

        nlu = get_nlu()
        parsed = nlu.parse(message.get("content", ""))

        if parsed.intent == Intent.DAILY_PUSH:
            return await self._generate_daily_report()

        return None

    async def _daily_push(self) -> None:
        """每日推送任务"""
        from arh.core.logger import get_logger
        logger = get_logger(__name__)
        logger.info("执行每日推送任务...")
        # TODO: 从数据库获取热点信息，推送到各通道

    async def _generate_daily_report(self) -> str:
        """生成每日报告"""
        # TODO: 从数据库获取今日热点
        return (
            "ARH 每日热点推送\n"
            "================\n\n"
            "功能开发中，敬请期待！\n\n"
            "配置 LLM 和爬虫后，将自动推送：\n"
            "- 最新 AI 论文\n"
            "- 热门开源模型\n"
            "- GitHub 趋势项目"
        )
