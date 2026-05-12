"""
CCF 会议截止date查询tool

from ccfddl/ccf-deadlines GitHub 仓库get CCF 推荐会议's投稿截止date，
support按 CCF 等级and领域筛选。

数据源: https://github.com/ccfddl/ccf-deadlines
结构: conference/{SUB}/{conf}.yml
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

# GitHub API getdirectorycolumntable
_GITHUB_API = "https://api.github.com/repos/ccfddl/ccf-deadlines/contents/conference"
# 单个会议 YAML 's raw URL
_RAW_BASE = "https://raw.githubusercontent.com/ccfddl/ccf-deadlines/main/conference"

# 领域 → 子directorymap
_FIELD_DIRS = {
    "ai": "AI",
    "artificial intelligence": "AI",
    "cv": "CV",
    "computer vision": "CV",
    "nlp": "NLP",
    "natural language processing": "NLP",
    "db": "DB",
    "database": "DB",
    "security": "SEC",
    "se": "SE",
    "software engineering": "SE",
    "network": "NET",
    "hpc": "HPC",
    "high performance computing": "HPC",
    "embedded": "EDT",
    "iot": "IOT",
    "graphics": "CG",
    "computer graphics": "CG",
    "multimedia": "MM",
    "hci": "HCI",
    "human-computer interaction": "HCI",
    "theory": "TH",
    "programming language": "PL",
    "pl": "PL",
    "architecture": "ARCH",
    "chip": "CHIP",
}

# CCF 等级 A 会议columntable（热门，用于优先load）
_PRIORITY_CONFS = [
    "AI/aaai", "AI/neurips", "AI/icml", "AI/iclr", "AI/ijcai",
    "CV/cvpr", "CV/iccv", "CV/eccv",
    "NLP/acl", "NLP/emnlp", "NLP/naacl",
    "DB/sigmod", "DB/vldb", "DB/icde",
    "SEC/ndss", "SEC/sp", "SEC/ccs", "SEC/usenixsec",
    "SE/icse", "SE/fse", "SE/ase",
    "NET/sigcomm", "NET/nsdi",
]

_DESC = (
    "Query upcoming CCF conference submission deadlines.\n"
    "Supports filtering by CCF rank and field.\n"
    "Use this tool when user wants to know 'which CCF Class A conferences are about to deadline' or 'what CCF conferences are in the CV field'.\n"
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
                    "description": "CCF rank filter: A, B, C (optional)",
                    "enum": ["A", "B", "C"],
                },
                "field": {
                    "type": "string",
                    "description": "Field filter (optional), e.g. AI, CV, NLP, DB, Security, SE, Network, etc.",
                },
                "months_ahead": {
                    "type": "integer",
                    "description": "Query deadlines within next few months, default 6 months",
                },
            },
        }

    def get_timeout(self) -> float:
        return 45.0

    def get_display_summary(self) -> str:
        return "查询CCF会议截止date"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        ccf_rank = (self._optional_str(kwargs, "ccf_rank") or "").upper()
        field = (self._optional_str(kwargs, "field") or "").lower()
        months_ahead = self._optional_int(kwargs, "months_ahead", default=6, min_val=1, max_val=24)

        # 确定要load's领域子directory
        target_dir = _FIELD_DIRS.get(field)

        # get会议columntable
        conf_paths = await self._get_conference_list(target_dir)
        if not conf_paths:
            return ToolResult.ok(
                f"未找to{f' {field} 领域' if field else ''}'s会议数据。"
                f"可用领域: AI, CV, NLP, DB, Security, SE, Network, HPC, IoT 等"
            )

        # load会议 YAML 数据（限制loadcount避免timeout）
        entries = await self._load_conferences(conf_paths[:30])
        if not entries:
            return ToolResult.network_error("无法load CCF 会议数据，请稍后retry。")

        # 筛选andformat化
        now = datetime.now(timezone.utc)
        cutoff = now + timedelta(days=months_ahead * 30)

        results: List[Dict[str, Any]] = []

        for entry in entries:
            entry_rank = (entry.get("ccf_rank") or "").upper()
            if ccf_rank and entry_rank != ccf_rank:
                continue

            # parse截止date
            deadline_str = entry.get("deadline", "")
            deadline_dt = _parse_deadline(deadline_str, entry.get("timezone", "UTC"))

            # time范围筛选
            if deadline_dt is not None:
                if deadline_dt < now:
                    continue
                if deadline_dt > cutoff:
                    continue
            elif not deadline_str:
                continue

            results.append({
                "conference": entry.get("title", ""),
                "year": entry.get("year", ""),
                "ccf_rank": entry_rank,
                "core_rank": entry.get("core_rank", ""),
                "deadline": deadline_str,
                "timezone": entry.get("timezone", ""),
                "url": entry.get("link", ""),
                "categories": entry.get("sub", ""),
                "date": entry.get("date", ""),
                "place": entry.get("place", ""),
                "_sort_key": deadline_dt or datetime.max.replace(tzinfo=timezone.utc),
            })

        results.sort(key=lambda r: r["_sort_key"])
        for r in results:
            del r["_sort_key"]

        if not results:
            rank_msg = f" CCF-{ccf_rank}" if ccf_rank else ""
            field_msg = f" {field} 领域" if field else ""
            return ToolResult.ok(
                f"未找to未来 {months_ahead} 个月内{rank_msg}{field_msg}'s会议截止date。"
            )

        formatted = []
        for i, r in enumerate(results, 1):
            formatted.append({
                "index": i,
                "conference": r["conference"],
                "year": r["year"],
                "ccf_rank": r["ccf_rank"],
                "core_rank": r["core_rank"],
                "deadline": r["deadline"],
                "timezone": r["timezone"],
                "url": r["url"],
                "categories": r["categories"],
            })

        rank_msg = f" CCF-{ccf_rank}" if ccf_rank else ""
        field_msg = f" ({field})" if field else ""
        return ToolResult.ok(
            output=f"找to {len(results)} 个{rank_msg}{field_msg}会议截止date",
            data={"count": len(results), "ccf_rank": ccf_rank, "field": field, "deadlines": formatted},
        )

    async def _get_conference_list(self, target_dir: str = None) -> List[str]:
        """from GitHub API get会议filecolumntable"""
        try:
            import httpx
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                if target_dir:
                    # load指定领域's会议
                    dirs = [target_dir]
                else:
                    # load所有领域子directory
                    resp = await client.get(_GITHUB_API)
                    if resp.status_code != 200:
                        # 回退：使用内置优先columntable
                        return _PRIORITY_CONFS
                    dirs = [
                        item["name"] for item in resp.json()
                        if item.get("type") == "dir"
                    ]

                conf_paths = []
                for d in dirs[:6]:  # 限制loadcount
                    resp = await client.get(f"{_GITHUB_API}/{d}")
                    if resp.status_code == 200:
                        for item in resp.json():
                            name = item.get("name", "")
                            if name.endswith(".yml"):
                                conf_paths.append(f"{d}/{name[:-4]}")
                    # 加速：每个领域最多 15 个
                    if len(conf_paths) >= 60:
                        break

                return conf_paths

        except Exception as e:
            logger.debug(f"get会议columntablefailed: {e}")
            return _PRIORITY_CONFS

    async def _load_conferences(self, conf_paths: List[str]) -> List[Dict[str, Any]]:
        """批量load会议 YAML 数据"""
        try:
            import yaml
        except ImportError:
            return []

        entries = []
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            # concurrentget，但限制concurrent数
            import asyncio
            sem = asyncio.Semaphore(5)

            async def _fetch_one(path: str) -> Optional[Dict]:
                url = f"{_RAW_BASE}/{path}.yml"
                async with sem:
                    try:
                        resp = await client.get(url)
                        if resp.status_code == 200:
                            data = yaml.safe_load(resp.text)
                            return data
                    except Exception:
                        pass
                return None

            tasks = [_fetch_one(p) for p in conf_paths]
            results = await asyncio.gather(*tasks)

        now = datetime.now(timezone.utc)
        current_year = now.year

        for data in results:
            if not data or not isinstance(data, dict):
                continue

            title = data.get("title", "")
            sub = data.get("sub", "")
            rank_info = data.get("rank", {})
            ccf_rank = rank_info.get("ccf", "") if isinstance(rank_info, dict) else ""
            core_rank = rank_info.get("core", "") if isinstance(rank_info, dict) else ""

            # 遍历每年's会议
            for conf in data.get("confs", []):
                if not isinstance(conf, dict):
                    continue

                year = conf.get("year", 0)
                # 只看今年and明年's
                if year and year not in (current_year, current_year + 1):
                    continue

                # parse deadline
                timeline = conf.get("timeline", [])
                deadline_str = ""
                if isinstance(timeline, list) and timeline:
                    first_dl = timeline[0] if isinstance(timeline[0], dict) else {}
                    deadline_str = first_dl.get("deadline", "")

                entries.append({
                    "title": title,
                    "year": str(year),
                    "ccf_rank": ccf_rank.upper() if ccf_rank else "",
                    "core_rank": core_rank.upper() if core_rank else "",
                    "sub": sub,
                    "deadline": deadline_str,
                    "timezone": conf.get("timezone", "UTC"),
                    "link": conf.get("link", ""),
                    "date": conf.get("date", ""),
                    "place": conf.get("place", ""),
                })

        return entries


def _parse_deadline(deadline_str: str, tz_name: str = "UTC") -> Optional[datetime]:
    """尝试parse截止datestring为 datetime"""
    if not deadline_str:
        return None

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
            dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue

    return None
