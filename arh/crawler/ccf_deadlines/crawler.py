"""
CCF 会议截止日期爬虫

从 ccfddl/ccf-deadlines 仓库获取 CCF 推荐会议的投稿截止日期。
"""

from typing import Any, Dict, List

import httpx

from arh.crawler.base import BaseCrawler, CrawlResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

DATA_URL = (
    "https://raw.githubusercontent.com/ccfddl/ccf-deadlines/main/conference/all_data.yml"
)


class CCFDeadlinesCrawler(BaseCrawler):
    """CCF 会议截止日期爬虫

    从 GitHub 上的 ccfddl/ccf-deadlines 仓库获取所有 CCF 推荐会议的
    投稿截止日期信息，包括 CCF 等级、CORE 等级、会议时间地点等。
    """

    source_name = "ccf_deadlines"
    category = "deadline"

    async def crawl(self) -> List[CrawlResult]:
        """爬取 CCF 会议截止日期数据"""
        logger.info("开始爬取 CCF 会议截止日期...")

        try:
            async with httpx.AsyncClient(
                **self.get_httpx_client_kwargs()
            ) as client:
                resp = await client.get(DATA_URL)
                resp.raise_for_status()
        except Exception as e:
            logger.error(f"获取 CCF 截止日期数据失败: {e}")
            return []

        try:
            import yaml
        except ImportError:
            logger.warning("PyYAML 未安装，请运行: pip install pyyaml")
            return []

        try:
            entries = yaml.safe_load(resp.text)
        except yaml.YAMLError as e:
            logger.error(f"解析 YAML 失败: {e}")
            return []

        if not isinstance(entries, list):
            logger.warning("CCF 数据格式不符合预期（期望列表）")
            return []

        results = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue

            title = entry.get("title", "")
            year = entry.get("year", "")
            conf_id = entry.get("id", "")
            link = entry.get("link", "")
            ccf_rank = entry.get("ccf_rank", "")
            core_rank = entry.get("core_rank", "")
            timezone_ = entry.get("timezone", "")
            date_ = entry.get("date", "")
            place = entry.get("place", "")
            tags = entry.get("tags", [])

            # deadline 是一个列表，每项含 timezone 和 deadline
            deadline_list = entry.get("deadline", [])
            # 取第一个 deadline 的日期字符串用于排序/显示
            deadline_str = ""
            if isinstance(deadline_list, list) and deadline_list:
                first_dl = deadline_list[0]
                if isinstance(first_dl, dict):
                    deadline_str = first_dl.get("deadline", "")
                elif isinstance(first_dl, str):
                    deadline_str = first_dl

            result = CrawlResult(
                source="ccf_deadlines",
                category="deadline",
                title=f"{title} {year}",
                url=link,
                metadata={
                    "ccf_rank": ccf_rank,
                    "core_rank": core_rank,
                    "deadline": deadline_str,
                    "deadline_list": deadline_list,
                    "timezone": timezone_,
                    "date": date_,
                    "place": place,
                    "tags": tags,
                    "conference_id": conf_id,
                },
            )

            if self.filter_by_keywords(result):
                results.append(result)

        logger.info(f"CCF 截止日期爬取完成: {len(results)} 条记录")
        return results
