"""
定时task调度module

基于 APScheduler 实现async定时task调度，
support插件注册定时task，满足爬取调度and推送等定时需求。
"""

from typing import Any, Callable, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from arh.core.logger import get_logger

logger = get_logger(__name__)


class Scheduler:
    """定时task调度器

    封装 APScheduler，提供简洁's定时task管理interface。
    """

    def __init__(self):
        self._scheduler = AsyncIOScheduler()
        self._jobs: dict = {}

    def start(self) -> None:
        """start调度器"""
        if not self._scheduler.running:
            self._scheduler.start()
            logger.info("定时task调度器已start")

    def shutdown(self, wait: bool = True) -> None:
        """close调度器"""
        if self._scheduler.running:
            self._scheduler.shutdown(wait=wait)
            logger.info("定时task调度器已close")

    def add_cron_job(
        self,
        func: Callable,
        job_id: Optional[str] = None,
        **cron_kwargs: Any,
    ) -> Optional[str]:
        """add cron 定时task

        Args:
            func: 要execute'sfunction
            job_id: task ID
            **cron_kwargs: cron parameter（year/month/day/hour/minute/second）

        Returns:
            task ID
        """
        cron_fields = {"year", "month", "day", "hour", "minute", "second", "day_of_week"}
        filtered = {k: v for k, v in cron_kwargs.items() if k in cron_fields}
        if not filtered:
            logger.warning("add cron taskfailed：未指定 cron parameter")
            return None

        trigger = CronTrigger(**filtered)
        job = self._scheduler.add_job(func, trigger=trigger, id=job_id)
        logger.info(f"add cron task: {func.__name__}, 触发规则: {filtered}")
        return job.id

    def add_interval_job(
        self,
        func: Callable,
        job_id: Optional[str] = None,
        **interval_kwargs: Any,
    ) -> Optional[str]:
        """add间隔定时task

        Args:
            func: 要execute'sfunction
            job_id: task ID
            **interval_kwargs: 间隔parameter（hours/minutes/seconds/days/weeks）

        Returns:
            task ID
        """
        interval_fields = {"weeks", "days", "hours", "minutes", "seconds"}
        filtered = {k: v for k, v in interval_kwargs.items() if k in interval_fields}
        if not filtered:
            logger.warning("add间隔taskfailed：未指定间隔parameter")
            return None

        trigger = IntervalTrigger(**filtered)
        job = self._scheduler.add_job(func, trigger=trigger, id=job_id)
        logger.info(f"add间隔task: {func.__name__}, 间隔: {filtered}")
        return job.id

    def remove_job(self, job_id: str) -> None:
        """delete定时task"""
        if self._scheduler.get_job(job_id):
            self._scheduler.remove_job(job_id)
            logger.info(f"delete定时task: {job_id}")
        else:
            logger.warning(f"定时tasknot存in: {job_id}")


# global调度器instance
scheduler = Scheduler()
