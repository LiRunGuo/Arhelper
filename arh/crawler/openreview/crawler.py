"""
OpenReview 会议论文爬虫

通过 OpenReview API v2 爬取顶会论文信息。
支持 ICLR、NeurIPS、ICML 等使用 OpenReview 系统的会议。

爬取策略（多层回退）:
1. API v2 (https://api2.openreview.net/notes) — 最优，结构化 JSON
2. API v1 (https://api.openreview.net/notes) — 兼容旧版会议
3. HTML 页面解析 — API 不可用时的最后手段

特性：
- 多层回退策略，确保最大可用性
- 支持多会议爬取
- 支持论文状态筛选（accepted/under_review/all）
- 自动分类与持久化
- 反爬处理（请求间隔、重试）
"""

import asyncio
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx

from arh.crawler.base import BaseCrawler, CrawlResult
from arh.core.logger import get_logger
from arh.core.events import event_bus

logger = get_logger(__name__)


class OpenReviewCrawler(BaseCrawler):
    """OpenReview 会议论文爬虫

    通过多种策略获取 OpenReview 上的会议论文信息。

    主要会议 ID 格式:
    - ICLR 2025: ICLR.cc/2025/Conference
    - NeurIPS 2025: NeurIPS.cc/2025/Conference
    - ICML 2025: ICML.cc/2025/Conference

    API 文档: https://docs.openreview.net/reference/api-v2
    """

    source_name = "openreview"
    category = "paper"

    API_V2_BASE = "https://api2.openreview.net"
    API_V1_BASE = "https://api.openreview.net"
    WEB_BASE = "https://openreview.net"

    # 默认爬取的会议列表
    DEFAULT_VENUES = [
        "ICLR.cc/2025/Conference",
        "NeurIPS.cc/2025/Conference",
        "ICML.cc/2025/Conference",
    ]

    # 会议简称映射
    VENUE_SHORT = {
        "ICLR.cc": "ICLR",
        "NeurIPS.cc": "NeurIPS",
        "ICML.cc": "ICML",
        "AAAI.cc": "AAAI",
        "ACL.cc": "ACL",
        "EMNLP.cc": "EMNLP",
        "CVPR.cc": "CVPR",
    }

    # 会议论文 venue 值映射（用于 content.venue 查询）
    VENUE_NAMES = {
        "ICLR.cc/2025/Conference": [
            "ICLR 2025 Conference",
            "ICLR 2025 Oral",
            "ICLR 2025 Poster",
            "ICLR 2025 Spotlight",
        ],
        "NeurIPS.cc/2025/Conference": [
            "NeurIPS 2025 Conference",
            "NeurIPS 2025 Oral",
            "NeurIPS 2025 Poster",
            "NeurIPS 2025 Spotlight",
        ],
        "ICML.cc/2025/Conference": [
            "ICML 2025 Conference",
            "ICML 2025 Oral",
            "ICML 2025 Poster",
            "ICML 2025 Spotlight",
        ],
    }

    async def crawl(self) -> List[CrawlResult]:
        """爬取 OpenReview 会议论文"""
        logger.info("开始爬取 OpenReview 会议论文...")

        max_retries = self.config.get("max_retries", 3)
        retry_delay = self.config.get("retry_delay", 10)
        venues = self.config.get("venues", self.DEFAULT_VENUES)
        status = self.config.get("status", "accepted")
        per_venue_limit = self.config.get("per_venue_limit", 50)

        for attempt in range(1, max_retries + 1):
            try:
                results = []
                async with httpx.AsyncClient(
                    **self.get_httpx_client_kwargs(
                        timeout=60.0,
                        headers={
                            "User-Agent": "Mozilla/5.0 (compatible; ARH-Bot/0.1; AI Research Helper)",
                            "Accept": "application/json, text/html",
                        },
                    ),
                ) as client:
                    for venue_id in venues:
                        venue_results = await self._fetch_venue_papers(
                            client, venue_id, status, per_venue_limit
                        )
                        results.extend(venue_results)
                        await asyncio.sleep(2)

                # 去重
                seen_urls = set()
                unique_results = []
                for r in results:
                    if r.url not in seen_urls:
                        seen_urls.add(r.url)
                        unique_results.append(r)

                filtered = [r for r in unique_results if self.filter_by_keywords(r)]

                self._last_crawl_time = time.time()
                logger.info(f"OpenReview 爬取完成: {len(filtered)} 篇论文（原始 {len(unique_results)} 篇）")
                return filtered

            except Exception as e:
                logger.warning(f"OpenReview 爬取失败 (尝试 {attempt}/{max_retries}): {e}")
                if attempt < max_retries:
                    await asyncio.sleep(retry_delay * attempt)
                else:
                    logger.error(f"OpenReview 爬取失败: 重试 {max_retries} 次后仍失败")
                    return []

        return []

    async def _fetch_venue_papers(
        self,
        client: httpx.AsyncClient,
        venue_id: str,
        status: str = "accepted",
        limit: int = 50,
    ) -> List[CrawlResult]:
        """获取指定会议的论文（多层回退）

        回退顺序:
        1. API v2 content.venueid 查询
        2. API v2 content.venue 查询
        3. API v1 invitation 查询
        4. HTML 页面解析
        """
        venue_short = self._get_venue_short(venue_id)
        logger.info(f"获取 {venue_short} 论文 (status={status})...")

        results = []

        # 策略1: API v2 — content.venueid
        if status in ("accepted", "all"):
            for vid in [f"{venue_id}/Submission", venue_id]:
                r = await self._api_v2_fetch_notes(client, {"content.venueid": vid}, limit)
                if r:
                    results.extend(r)
                    logger.info(f"{venue_short}: API v2 venueid 获取 {len(r)} 篇")
                    break
                await asyncio.sleep(1)

        # 策略2: API v2 — content.venue
        if not results and status in ("accepted", "all"):
            venue_names = self.VENUE_NAMES.get(venue_id, [])
            for vname in venue_names:
                r = await self._api_v2_fetch_notes(client, {"content.venue": vname}, limit)
                if r:
                    results.extend(r)
                    logger.info(f"{venue_short}: API v2 venue 获取 {len(r)} 篇")
                    break
                await asyncio.sleep(1)

        # 策略3: API v2 — invitation
        if not results or status in ("under_review", "all"):
            r = await self._api_v2_fetch_notes(
                client, {"invitation": f"{venue_id}/-/Submission"}, limit
            )
            if r:
                existing_ids = {res.metadata.get("openreview_id") for res in results}
                for note in r:
                    if note.metadata.get("openreview_id") not in existing_ids:
                        results.append(note)
                logger.info(f"{venue_short}: API v2 invitation 获取 {len(r)} 篇")

        # 策略4: API v1 回退
        if not results:
            r = await self._api_v1_fetch_notes(client, venue_id, limit)
            if r:
                results.extend(r)
                logger.info(f"{venue_short}: API v1 获取 {len(r)} 篇")

        # 策略5: HTML 页面解析
        if not results:
            r = await self._html_fetch_papers(client, venue_id, limit)
            if r:
                results.extend(r)
                logger.info(f"{venue_short}: HTML 解析获取 {len(r)} 篇")

        results = results[:limit]
        logger.info(f"{venue_short}: 总计获取 {len(results)} 篇论文")
        return results

    # ---- API v2 ----

    async def _api_v2_fetch_notes(
        self,
        client: httpx.AsyncClient,
        params: Dict[str, str],
        limit: int = 50,
    ) -> List[CrawlResult]:
        """通过 API v2 查询 notes"""
        url = f"{self.API_V2_BASE}/notes"
        query_params = {**params, "limit": min(limit, 1000)}

        try:
            resp = await client.get(url, params=query_params)
            if resp.status_code == 403:
                return []
            resp.raise_for_status()
            data = resp.json()
            notes = data.get("notes", [])

            venue_id = self._extract_venue_id(params)
            return [self._parse_note_v2(note, venue_id) for note in notes]

        except Exception as e:
            logger.debug(f"API v2 请求失败: {e}")
            return []

    # ---- API v1 (回退) ----

    async def _api_v1_fetch_notes(
        self,
        client: httpx.AsyncClient,
        venue_id: str,
        limit: int = 50,
    ) -> List[CrawlResult]:
        """通过 API v1 查询 notes（回退方案）"""
        url = f"{self.API_V1_BASE}/notes"
        params = {
            "invitation": f"{venue_id}/-/Submission",
            "limit": min(limit, 1000),
        }

        try:
            resp = await client.get(url, params=params)
            if resp.status_code == 403:
                return []
            resp.raise_for_status()
            data = resp.json()
            notes = data.get("notes", [])

            return [self._parse_note_v1(note, venue_id) for note in notes]

        except Exception as e:
            logger.debug(f"API v1 请求失败: {e}")
            return []

    # ---- HTML 页面解析（最终回退） ----

    async def _html_fetch_papers(
        self,
        client: httpx.AsyncClient,
        venue_id: str,
        limit: int = 50,
    ) -> List[CrawlResult]:
        """通过 HTML 页面解析获取论文（最终回退方案）

        访问 OpenReview 网站的会议页面，解析 HTML 提取论文信息。
        """
        # 构建页面 URL
        venue_path = venue_id.replace(".", "/").replace("/cc/", "/")
        url = f"{self.WEB_BASE}/group?id={venue_id}"

        try:
            resp = await client.get(url)
            if resp.status_code != 200:
                return []

            html = resp.text
            # 从 HTML 中提取论文 ID（格式：forum?id=XXXX）
            paper_ids = re.findall(r'forum\?id=([A-Za-z0-9_=/+.-]+)', html)
            # 去重
            paper_ids = list(dict.fromkeys(paper_ids))[:limit]

            results = []
            for pid in paper_ids:
                result = CrawlResult(
                    source="openreview",
                    category="paper",
                    title=f"Paper {pid}",  # 标题需要进一步获取
                    url=f"{self.WEB_BASE}/forum?id={pid}",
                    abstract="",
                    authors=[],
                    keywords=[],
                    metadata={
                        "openreview_id": pid,
                        "pdf_link": f"{self.WEB_BASE}/pdf?id={pid}",
                        "venue_id": venue_id,
                        "venue_short": self._get_venue_short(venue_id),
                        "fetch_method": "html",
                    },
                )
                results.append(result)

            # 如果获取到了 paper IDs，尝试逐个获取详情
            if results:
                detail_results = await self._enrich_from_api(client, results, venue_id)
                if detail_results:
                    return detail_results

            return results

        except Exception as e:
            logger.debug(f"HTML 页面解析失败: {e}")
            return []

    async def _enrich_from_api(
        self,
        client: httpx.AsyncClient,
        results: List[CrawlResult],
        venue_id: str,
    ) -> List[CrawlResult]:
        """尝试从 API 获取论文详情以丰富 HTML 解析的结果"""
        enriched = []
        for r in results:
            pid = r.metadata.get("openreview_id", "")
            if not pid:
                enriched.append(r)
                continue

            # 尝试 API v2 获取详情
            url = f"{self.API_V2_BASE}/notes?id={pid}"
            try:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    notes = data.get("notes", [])
                    if notes:
                        parsed = self._parse_note_v2(notes[0], venue_id)
                        enriched.append(parsed)
                        continue
            except Exception:
                pass

            # 尝试 API v1
            url = f"{self.API_V1_BASE}/notes?id={pid}"
            try:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    notes = data.get("notes", [])
                    if notes:
                        parsed = self._parse_note_v1(notes[0], venue_id)
                        enriched.append(parsed)
                        continue
            except Exception:
                pass

            enriched.append(r)
            await asyncio.sleep(0.5)

        return enriched

    # ---- 解析器 ----

    def _parse_note_v2(self, note: Dict[str, Any], venue_id: str) -> CrawlResult:
        """解析 API v2 Note 对象

        v2 格式: content 字段值为 {"value": ...} 结构
        """
        content = note.get("content", {})

        def get_value(field: str, default: Any = "") -> Any:
            val = content.get(field, {})
            if isinstance(val, dict):
                return val.get("value", default)
            return val if val else default

        paper_id = note.get("id", "")
        title = get_value("title", "Untitled")
        abstract = get_value("abstract", "")
        keywords = get_value("keywords", [])
        primary_area = get_value("primary_area", "")
        tldr = get_value("TLDR", "")
        venue = get_value("venue", "")

        authors_raw = get_value("authors", [])
        if isinstance(authors_raw, list):
            authors = [a if isinstance(a, str) else a.get("username", "") for a in authors_raw]
        else:
            authors = []

        forum_link = f"{self.WEB_BASE}/forum?id={paper_id}"
        pdf_link = f"{self.WEB_BASE}/pdf?id={paper_id}"

        cdate = note.get("cdate", 0)
        published_at = ""
        if cdate:
            try:
                published_at = datetime.fromtimestamp(cdate / 1000, tz=timezone.utc).isoformat()
            except (ValueError, OSError):
                pass

        venue_short = self._get_venue_short(venue_id)
        all_keywords = list(keywords) if isinstance(keywords, list) else []
        if primary_area and primary_area not in all_keywords:
            all_keywords.append(primary_area)

        full_abstract = abstract.replace("\n", " ") if abstract else ""
        if tldr and tldr not in full_abstract:
            full_abstract = f"[TL;DR] {tldr}\n\n{full_abstract}"

        return CrawlResult(
            source="openreview",
            category="paper",
            title=title,
            url=forum_link,
            abstract=full_abstract,
            authors=authors,
            keywords=all_keywords,
            metadata={
                "openreview_id": paper_id,
                "pdf_link": pdf_link,
                "published_at": published_at,
                "venue_id": venue_id,
                "venue_short": venue_short,
                "venue_full": venue,
                "primary_area": primary_area,
                "tldr": tldr,
                "fetch_method": "api_v2",
            },
        )

    def _parse_note_v1(self, note: Dict[str, Any], venue_id: str) -> CrawlResult:
        """解析 API v1 Note 对象

        v1 格式: content 字段值为直接值（无 {"value": ...} 包装）
        """
        content = note.get("content", {})

        paper_id = note.get("id", "")
        title = content.get("title", "Untitled")
        abstract = content.get("abstract", "")
        keywords = content.get("keywords", [])
        primary_area = content.get("primary_area", "")
        tldr = content.get("TLDR", "")
        venue = content.get("venue", "")

        # v1 作者可能是字符串列表
        authors = content.get("authors", [])
        if isinstance(authors, str):
            authors = [a.strip() for a in authors.split(",")]

        forum_link = f"{self.WEB_BASE}/forum?id={paper_id}"
        pdf_link = f"{self.WEB_BASE}/pdf?id={paper_id}"

        cdate = note.get("cdate", 0)
        published_at = ""
        if cdate:
            try:
                published_at = datetime.fromtimestamp(cdate / 1000, tz=timezone.utc).isoformat()
            except (ValueError, OSError):
                pass

        venue_short = self._get_venue_short(venue_id)
        all_keywords = list(keywords) if isinstance(keywords, list) else []
        if primary_area and primary_area not in all_keywords:
            all_keywords.append(primary_area)

        full_abstract = abstract.replace("\n", " ") if abstract else ""
        if tldr and tldr not in full_abstract:
            full_abstract = f"[TL;DR] {tldr}\n\n{full_abstract}"

        return CrawlResult(
            source="openreview",
            category="paper",
            title=title,
            url=forum_link,
            abstract=full_abstract,
            authors=authors,
            keywords=all_keywords,
            metadata={
                "openreview_id": paper_id,
                "pdf_link": pdf_link,
                "published_at": published_at,
                "venue_id": venue_id,
                "venue_short": venue_short,
                "venue_full": venue,
                "primary_area": primary_area,
                "tldr": tldr,
                "fetch_method": "api_v1",
            },
        )

    # ---- 工具方法 ----

    def _extract_venue_id(self, params: Dict[str, str]) -> str:
        """从查询参数中提取 venue_id"""
        for v in params.values():
            if ".cc/" in str(v):
                parts = str(v).split("/")
                if len(parts) >= 3:
                    return f"{parts[0]}/{parts[1]}/{parts[2]}"
        return ""

    def _get_venue_short(self, venue_id: str) -> str:
        """从会议 ID 提取简称"""
        parts = venue_id.split("/")
        org = parts[0] if parts else venue_id
        year = parts[1] if len(parts) > 1 else ""

        short_name = self.VENUE_SHORT.get(org, org.replace(".cc", ""))
        return f"{short_name} {year}" if year else short_name

    async def crawl_and_save(self, db_session=None) -> int:
        """爬取并保存到数据库"""
        results = await self.crawl()
        if not results:
            return 0

        saved_count = 0
        if db_session:
            from arh.data.models import Paper
            from sqlalchemy import select

            for result in results:
                stmt = select(Paper).where(Paper.uid == result.uid)
                existing = db_session.execute(stmt).scalar_one_or_none()

                if existing:
                    existing.extra_info = result.metadata
                    existing.updated_at = datetime.now(timezone.utc)
                else:
                    from arh.processor.classifier import classifier
                    sub_category = classifier.classify_domain(result.title, result.abstract)

                    published_at = None
                    pub_str = result.metadata.get("published_at", "")
                    if pub_str:
                        try:
                            published_at = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
                        except (ValueError, TypeError):
                            pass

                    paper = Paper(
                        uid=result.uid,
                        title=result.title,
                        url=result.url,
                        abstract=result.abstract,
                        authors=result.authors,
                        keywords=result.keywords,
                        source="openreview",
                        category="paper",
                        sub_category=sub_category,
                        extra_info=result.metadata,
                        published_at=published_at,
                        crawled_at=datetime.now(timezone.utc),
                    )
                    db_session.add(paper)
                    saved_count += 1

            db_session.commit()
            logger.info(f"OpenReview 爬取结果保存: 新增 {saved_count} 篇, 更新 {len(results) - saved_count} 篇")
        else:
            saved_count = len(results)

        for result in results:
            await event_bus.publish("crawler.new_paper", result.to_dict())

        return saved_count
