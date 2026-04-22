"""
定时任务调度模块

基于 APScheduler 实现异步定时任务调度，
支持插件注册定时任务，满足爬取调度和推送等定时需求。
"""

from typing import Any, Callable, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from arh.core.logger import get_logger

logger = get_logger(__name__)


class Scheduler:
    """定时任务调度器

    封装 APScheduler，提供简洁的定时任务管理接口。
    """

    def __init__(self):
        self._scheduler = AsyncIOScheduler()
        self._jobs: dict = {}

    def start(self) -> None:
        """启动调度器"""
        if not self._scheduler.running:
            self._scheduler.start()
            logger.info("定时任务调度器已启动")

    def shutdown(self, wait: bool = True) -> None:
        """关闭调度器"""
        if self._scheduler.running:
            self._scheduler.shutdown(wait=wait)
            logger.info("定时任务调度器已关闭")

    def add_cron_job(
        self,
        func: Callable,
        job_id: Optional[str] = None,
        **cron_kwargs: Any,
    ) -> Optional[str]:
        """添加 cron 定时任务

        Args:
            func: 要执行的函数
            job_id: 任务 ID
            **cron_kwargs: cron 参数（year/month/day/hour/minute/second）

        Returns:
            任务 ID
        """
        cron_fields = {"year", "month", "day", "hour", "minute", "second", "day_of_week"}
        filtered = {k: v for k, v in cron_kwargs.items() if k in cron_fields}
        if not filtered:
            logger.warning("添加 cron 任务失败：未指定 cron 参数")
            return None

        trigger = CronTrigger(**filtered)
        job = self._scheduler.add_job(func, trigger=trigger, id=job_id)
        logger.info(f"添加 cron 任务: {func.__name__}, 触发规则: {filtered}")
        return job.id

    def add_interval_job(
        self,
        func: Callable,
        job_id: Optional[str] = None,
        **interval_kwargs: Any,
    ) -> Optional[str]:
        """添加间隔定时任务

        Args:
            func: 要执行的函数
            job_id: 任务 ID
            **interval_kwargs: 间隔参数（hours/minutes/seconds/days/weeks）

        Returns:
            任务 ID
        """
        interval_fields = {"weeks", "days", "hours", "minutes", "seconds"}
        filtered = {k: v for k, v in interval_kwargs.items() if k in interval_fields}
        if not filtered:
            logger.warning("添加间隔任务失败：未指定间隔参数")
            return None

        trigger = IntervalTrigger(**filtered)
        job = self._scheduler.add_job(func, trigger=trigger, id=job_id)
        logger.info(f"添加间隔任务: {func.__name__}, 间隔: {filtered}")
        return job.id

    def remove_job(self, job_id: str) -> None:
        """删除定时任务"""
        if self._scheduler.get_job(job_id):
            self._scheduler.remove_job(job_id)
            logger.info(f"删除定时任务: {job_id}")
        else:
            logger.warning(f"定时任务不存在: {job_id}")


# 全局调度器实例
scheduler = Scheduler()
