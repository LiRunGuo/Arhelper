"""
CCF 会议截止日期查询工具

从 ccfddl/ccf-deadlines GitHub 仓库获取 CCF 推荐会议的投稿截止日期，
支持按 CCF 等级和领域筛选。

数据源: https://github.com/ccfddl/ccf-deadlines
结构: conference/{SUB}/{conf}.yml
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

# GitHub API 获取目录列表
_GITHUB_API = "https://api.github.com/repos/ccfddl/ccf-deadlines/contents/conference"
# 单个会议 YAML 的 raw URL
_RAW_BASE = "https://raw.githubusercontent.com/ccfddl/ccf-deadlines/main/conference"

# 领域 → 子目录映射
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

# CCF 等级 A 会议列表（热门，用于优先加载）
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
        return 45.0

    def get_display_summary(self) -> str:
        return "查询CCF会议截止日期"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        ccf_rank = (self._optional_str(kwargs, "ccf_rank") or "").upper()
        field = (self._optional_str(kwargs, "field") or "").lower()
        months_ahead = self._optional_int(kwargs, "months_ahead", default=6, min_val=1, max_val=24)

        # 确定要加载的领域子目录
        target_dir = _FIELD_DIRS.get(field)

        # 获取会议列表
        conf_paths = await self._get_conference_list(target_dir)
        if not conf_paths:
            return ToolResult.ok(
                f"未找到{f' {field} 领域' if field else ''}的会议数据。"
                f"可用领域: AI, CV, NLP, DB, Security, SE, Network, HPC, IoT 等"
            )

        # 加载会议 YAML 数据（限制加载数量避免超时）
        entries = await self._load_conferences(conf_paths[:30])
        if not entries:
            return ToolResult.network_error("无法加载 CCF 会议数据，请稍后重试。")

        # 筛选和格式化
        now = datetime.now(timezone.utc)
        cutoff = now + timedelta(days=months_ahead * 30)

        results: List[Dict[str, Any]] = []

        for entry in entries:
            entry_rank = (entry.get("ccf_rank") or "").upper()
            if ccf_rank and entry_rank != ccf_rank:
                continue

            # 解析截止日期
            deadline_str = entry.get("deadline", "")
            deadline_dt = _parse_deadline(deadline_str, entry.get("timezone", "UTC"))

            # 时间范围筛选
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
                f"未找到未来 {months_ahead} 个月内{rank_msg}{field_msg}的会议截止日期。"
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
            output=f"找到 {len(results)} 个{rank_msg}{field_msg}会议截止日期",
            data={"count": len(results), "ccf_rank": ccf_rank, "field": field, "deadlines": formatted},
        )

    async def _get_conference_list(self, target_dir: str = None) -> List[str]:
        """从 GitHub API 获取会议文件列表"""
        try:
            import httpx
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                if target_dir:
                    # 加载指定领域的会议
                    dirs = [target_dir]
                else:
                    # 加载所有领域子目录
                    resp = await client.get(_GITHUB_API)
                    if resp.status_code != 200:
                        # 回退：使用内置优先列表
                        return _PRIORITY_CONFS
                    dirs = [
                        item["name"] for item in resp.json()
                        if item.get("type") == "dir"
                    ]

                conf_paths = []
                for d in dirs[:6]:  # 限制加载数量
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
            logger.debug(f"获取会议列表失败: {e}")
            return _PRIORITY_CONFS

    async def _load_conferences(self, conf_paths: List[str]) -> List[Dict[str, Any]]:
        """批量加载会议 YAML 数据"""
        try:
            import yaml
        except ImportError:
            return []

        entries = []
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            # 并发获取，但限制并发数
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

            # 遍历每年的会议
            for conf in data.get("confs", []):
                if not isinstance(conf, dict):
                    continue

                year = conf.get("year", 0)
                # 只看今年和明年的
                if year and year not in (current_year, current_year + 1):
                    continue

                # 解析 deadline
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
    """尝试解析截止日期字符串为 datetime"""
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
