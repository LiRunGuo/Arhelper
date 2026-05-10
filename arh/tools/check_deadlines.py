"""
CCF 会议截止日期查询工具

从 ccfddl/ccf-deadlines 获取 CCF 推荐会议的投稿截止日期，
支持按 CCF 等级和领域筛选。
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import httpx

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

DATA_URL = (
    "https://raw.githubusercontent.com/ccfddl/ccf-deadlines/main/conference/all_data.yml"
)

# 领域标签映射：用户输入 → YAML tags 中的值
_FIELD_ALIASES = {
    "ai": ["ai"],
    "cv": ["cv"],
    "computer vision": ["cv"],
    "nlp": ["nlp"],
    "natural language processing": ["nlp"],
    "db": ["db"],
    "database": ["db"],
    "security": ["security"],
    "se": ["se"],
    "software engineering": ["se"],
    "network": ["network"],
    "hpc": ["hpc"],
    "high performance computing": ["hpc"],
    "embedded": ["embedded"],
    "iot": ["iot"],
    "graphics": ["graphics"],
    "multimedia": ["multimedia"],
    "hci": ["hci"],
    "human-computer interaction": ["hci"],
    "theory": ["theory"],
    "programming language": ["pl"],
    "pl": ["pl"],
    "architecture": ["architecture"],
    "chip": ["chip"],
}

_DESC = (
    "查询即将到来的 CCF 会议投稿截止日期。支持按 CCF 等级和领域筛选。"
    "当用户想知道「哪些 CCF A 类会议快要截稿了」「CV 领域有哪些 CCF 会议」时使用此工具。"
)


class CheckDeadlinesTool(BaseTool):
    concurrency_class = "parallel_safe"

    @property
    def name(self) -> str:
        return "check_deadlines"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "ccf_rank": {
                    "type": "string",
                    "description": "CCF 等级筛选: A, B, C（可选）",
                    "enum": ["A", "B", "C"],
                },
                "field": {
                    "type": "string",
                    "description": "领域筛选（可选），如 AI, CV, NLP, DB, Security, SE, Network 等",
                },
                "months_ahead": {
                    "type": "integer",
                    "description": "查询未来几个月内的截止日期，默认6个月",
                },
            },
        }

    def get_timeout(self) -> float:
        return 30.0

    def get_display_summary(self) -> str:
        return "查询CCF会议截止日期"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        ccf_rank = self._optional_str(kwargs, "ccf_rank").upper()
        field = self._optional_str(kwargs, "field").lower()
        months_ahead = self._optional_int(kwargs, "months_ahead", default=6, min_val=1, max_val=24)

        # 获取 YAML 数据
        try:
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                resp = await client.get(DATA_URL)
                resp.raise_for_status()
        except Exception as e:
            return ToolResult.network_error(f"获取 CCF 截止日期数据失败: {e}")

        try:
            import yaml
        except ImportError:
            return ToolResult.internal_error("PyYAML 未安装，请运行: pip install pyyaml")

        try:
            entries = yaml.safe_load(resp.text)
        except Exception as e:
            return ToolResult.internal_error(f"解析 YAML 失败: {e}")

        if not isinstance(entries, list):
            return ToolResult.internal_error("CCF 数据格式不符合预期")

        # 解析领域别名
        target_tags = set()
        if field:
            target_tags = set(_FIELD_ALIASES.get(field, [field]))

        now = datetime.now(timezone.utc)
        cutoff = now + timedelta(days=months_ahead * 30)

        results: List[Dict[str, Any]] = []

        for entry in entries:
            if not isinstance(entry, dict):
                continue

            entry_rank = (entry.get("ccf_rank") or "").upper()

            # CCF 等级筛选
            if ccf_rank and entry_rank != ccf_rank:
                continue

            # 领域筛选
            entry_tags = [t.lower() for t in (entry.get("tags") or [])]
            if target_tags and not target_tags.intersection(entry_tags):
                continue

            # 解析截止日期
            deadline_list = entry.get("deadline", [])
            deadline_str = ""
            deadline_dt = None

            if isinstance(deadline_list, list) and deadline_list:
                first_dl = deadline_list[0]
                if isinstance(first_dl, dict):
                    deadline_str = first_dl.get("deadline", "")
                    tz_name = first_dl.get("timezone", entry.get("timezone", "UTC"))
                else:
                    deadline_str = str(first_dl)
                    tz_name = entry.get("timezone", "UTC")

                if deadline_str:
                    deadline_dt = _parse_deadline(deadline_str, tz_name)

            # 时间范围筛选
            if deadline_dt is not None:
                if deadline_dt < now:
                    continue
                if deadline_dt > cutoff:
                    continue
            elif not deadline_str:
                # 无截止日期的跳过
                continue

            results.append({
                "conference": entry.get("title", ""),
                "year": entry.get("year", ""),
                "ccf_rank": entry_rank,
                "core_rank": entry.get("core_rank", ""),
                "deadline": deadline_str,
                "timezone": entry.get("timezone", ""),
                "url": entry.get("link", ""),
                "categories": entry.get("tags", []),
                "date": entry.get("date", ""),
                "place": entry.get("place", ""),
                "_sort_key": deadline_dt or datetime.max.replace(tzinfo=timezone.utc),
            })

        # 按截止日期升序排列
        results.sort(key=lambda r: r["_sort_key"])

        # 移除内部排序键
        for r in results:
            del r["_sort_key"]

        if not results:
            rank_msg = f" CCF-{ccf_rank}" if ccf_rank else ""
            field_msg = f" {field} 领域" if field else ""
            return ToolResult.ok(
                f"未找到未来 {months_ahead} 个月内{rank_msg}{field_msg}的会议截止日期。"
            )

        formatted = []
        for i, r in enumerate(results, 1):
            entry = {
                "index": i,
                "conference": r["conference"],
                "year": r["year"],
                "ccf_rank": r["ccf_rank"],
                "core_rank": r["core_rank"],
                "deadline": r["deadline"],
                "timezone": r["timezone"],
                "url": r["url"],
                "categories": r["categories"],
            }
            formatted.append(entry)

        rank_msg = f" CCF-{ccf_rank}" if ccf_rank else ""
        field_msg = f" ({field})" if field else ""
        return ToolResult.ok(
            output=f"找到 {len(results)} 个{rank_msg}{field_msg}会议截止日期",
            data={"count": len(results), "ccf_rank": ccf_rank, "field": field, "deadlines": formatted},
        )


def _parse_deadline(deadline_str: str, tz_name: str = "UTC") -> datetime:
    """尝试解析截止日期字符串为 datetime

    支持常见格式: "2025-05-15 23:59", "2025-05-15T23:59:59", 等
    """
    if not deadline_str:
        return None

    # 常见格式列表
    formats = [
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
    ]

    for fmt in formats:
        try:
            dt = datetime.strptime(deadline_str, fmt)
            # 替换时区信息（简化处理，用 UTC 替代）
            dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue

    return None
