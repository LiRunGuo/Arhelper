"""
GitHub Trending 爬虫

从 https://github.com/trending 爬取最新热门开源项目信息。
支持按编程语言筛选和按时间范围（daily/weekly/monthly）筛选。

特性：
- HTML 解析提取项目信息
- 支持语言/时间范围筛选
- 自动分类与持久化
- 反爬处理（请求间隔、User-Agent）
"""

import asyncio
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from html.parser import HTMLParser

from arh.crawler.base import BaseCrawler, CrawlResult
from arh.core.logger import get_logger
from arh.core.events import event_bus

logger = get_logger(__name__)


class GitHubTrendingParser(HTMLParser):
    """GitHub Trending 页面 HTML 解析器

    解析 GitHub Trending 页面，提取每个仓库的信息。
    页面结构: article.Box-row 包含单个仓库信息。
    """

    def __init__(self):
        super().__init__()
        self.repos: List[Dict[str, Any]] = []
        self._current_repo: Dict[str, Any] = {}
        self._in_article = False
        self._in_h2 = False
        self._in_desc = False
        self._in_lang = False
        self._capture_text = False
        self._captured_text = ""
        self._current_href = ""
        self._depth = 0
        self._article_depth = 0

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)

        if tag == "article":
            self._in_article = True
            self._article_depth = self._depth
            self._current_repo = {
                "name": "",
                "url": "",
                "description": "",
                "language": "",
                "stars": 0,
                "forks": 0,
                "stars_today": 0,
                "built_by": [],
                "topics": [],
            }

        if self._in_article:
            if tag == "h2":
                self._in_h2 = True
            elif self._in_h2 and tag == "a":
                self._current_href = attrs_dict.get("href", "")
            elif tag == "p" and "col-9" in attrs_dict.get("class", ""):
                self._in_desc = True
                self._capture_text = True
                self._captured_text = ""
            elif attrs_dict.get("itemprop") == "programmingLanguage":
                self._in_lang = True
                self._capture_text = True
                self._captured_text = ""
            elif tag == "a" and "/stargazers" in attrs_dict.get("href", ""):
                self._capture_text = True
                self._captured_text = ""
                self._current_repo["_capturing_stars"] = True
            elif tag == "a" and "/forks" in attrs_dict.get("href", ""):
                self._capture_text = True
                self._captured_text = ""
                self._current_repo["_capturing_forks"] = True
            elif tag == "a" and "topic-tag" in attrs_dict.get("class", ""):
                self._capture_text = True
                self._captured_text = ""
                self._current_repo["_capturing_topic"] = True
            # 今日星标: 通常在 span.d-inline-block.float-sm-right 中
            elif tag == "span" and "d-inline-block" in attrs_dict.get("class", ""):
                self._capture_text = True
                self._captured_text = ""
                self._current_repo["_capturing_stars_today"] = True

        self._depth += 1

    def handle_endtag(self, tag):
        self._depth -= 1

        if tag == "article" and self._in_article and self._depth == self._article_depth:
            self._in_article = False
            if self._current_repo.get("name"):
                self.repos.append(self._current_repo)
            self._current_repo = {}

        if self._in_article:
            if tag == "h2":
                self._in_h2 = False
            elif tag == "p" and self._in_desc:
                self._in_desc = False
                self._capture_text = False
                self._current_repo["description"] = self._captured_text.strip()
            elif tag == "span" and self._in_lang:
                self._in_lang = False
                self._capture_text = False
                self._current_repo["language"] = self._captured_text.strip()
            elif tag == "a":
                if self._current_repo.get("_capturing_stars"):
                    self._capture_text = False
                    self._current_repo["stars"] = self._parse_count(self._captured_text)
                    self._current_repo.pop("_capturing_stars", None)
                elif self._current_repo.get("_capturing_forks"):
                    self._capture_text = False
                    self._current_repo["forks"] = self._parse_count(self._captured_text)
                    self._current_repo.pop("_capturing_forks", None)
                elif self._current_repo.get("_capturing_topic"):
                    self._capture_text = False
                    self._current_repo.setdefault("topics", []).append(self._captured_text.strip())
                    self._current_repo.pop("_capturing_topic", None)
            elif tag == "span" and self._current_repo.get("_capturing_stars_today"):
                self._capture_text = False
                match = re.search(r'([\d,]+)', self._captured_text)
                if match:
                    self._current_repo["stars_today"] = self._parse_count(match.group(1))
                self._current_repo.pop("_capturing_stars_today", None)

    def handle_data(self, data):
        if self._capture_text:
            self._captured_text += data

        # 提取仓库全名 (owner/repo) from h2 > a
        if self._in_h2 and data.strip():
            # 仓库全名可能在多个文本节点中
            text = data.strip().replace("\n", "").replace(" ", "")
            if "/" in text:
                self._current_repo["name"] = text
            elif self._current_href:
                # 从 href 提取
                href = self._current_href
                if not href.startswith("/"):
                    href = "/" + href
                name = href.strip("/")
                if name and "/" in name:
                    self._current_repo["name"] = name
                    self._current_repo["url"] = f"https://github.com{href}"

    @staticmethod
    def _parse_count(text: str) -> int:
        """解析数量文本 (如 '41,084' → 41084, '5.2k' → 5200)"""
        text = text.strip().replace(",", "")
        if not text:
            return 0
        try:
            if text.endswith("k"):
                return int(float(text[:-1]) * 1000)
            elif text.endswith("M"):
                return int(float(text[:-1]) * 1000000)
            return int(float(text))
        except (ValueError, TypeError):
            return 0


class GithubTrendingCrawler(BaseCrawler):
    """GitHub Trending 开源项目爬虫

    从 GitHub Trending 页面爬取热门开源项目。
    支持：
    - 按编程语言筛选
    - 按时间范围筛选 (daily/weekly/monthly)
    - 自动分类 AI 相关项目
    """

    source_name = "github_trending"
    category = "project"

    # AI 相关编程语言（用于默认筛选）
    AI_LANGUAGES = ["python", "jupyter notebook", "typescript", "rust", "c++"]

    # AI 关键词（用于从所有语言的项目中筛选 AI 相关项目）
    AI_KEYWORDS = [
        "ai", "ml", "deep-learning", "machine-learning", "nlp", "llm",
        "transformer", "gpt", "diffusion", "neural", "model", "training",
        "inference", "rag", "agent", "chatbot", "embedding", "vision",
        "reinforcement", "generative", "stable-diffusion", "langchain",
        "pytorch", "tensorflow", "huggingface", "openai", "claude",
        "lora", "fine-tuning", "prompt", "copilot", "autonomous",
    ]

    TRENDING_URL = "https://github.com/trending"

    async def crawl(self) -> List[CrawlResult]:
        """爬取 GitHub Trending 项目"""
        logger.info("开始爬取 GitHub Trending...")

        max_retries = self.config.get("max_retries", 3)
        retry_delay = self.config.get("retry_delay", 10)
        since = self.config.get("since", "daily")  # daily/weekly/monthly
        languages = self.config.get("languages", ["python"])  # 默认只爬 Python

        for attempt in range(1, max_retries + 1):
            try:
                results = []
                async with httpx.AsyncClient(
                    **self.get_httpx_client_kwargs(
                        timeout=30.0,
                        headers={
                            "User-Agent": "Mozilla/5.0 (compatible; ARH-Bot/0.1; AI Research Helper)",
                            "Accept": "text/html,application/xhtml+xml",
                        },
                    ),
                ) as client:
                    # 按语言爬取
                    for lang in languages:
                        lang_results = await self._fetch_trending(client, lang, since)
                        results.extend(lang_results)
                        await asyncio.sleep(2)  # 请求间隔

                    # 如果没有指定语言，获取全量
                    if not languages:
                        all_results = await self._fetch_trending(client, "", since)
                        results.extend(all_results)

                # 去重
                seen_urls = set()
                unique_results = []
                for r in results:
                    if r.url not in seen_urls:
                        seen_urls.add(r.url)
                        unique_results.append(r)

                # 关键词过滤（如果设置了自定义关键词则用自定义，否则用 AI 关键词）
                if self.keywords:
                    filtered = [r for r in unique_results if self.filter_by_keywords(r)]
                else:
                    filtered = self._filter_ai_related(unique_results)

                self._last_crawl_time = time.time()
                logger.info(f"GitHub Trending 爬取完成: {len(filtered)} 个项目（原始 {len(unique_results)} 个）")
                return filtered

            except Exception as e:
                logger.warning(f"GitHub Trending 爬取失败 (尝试 {attempt}/{max_retries}): {e}")
                if attempt < max_retries:
                    await asyncio.sleep(retry_delay * attempt)
                else:
                    logger.error(f"GitHub Trending 爬取失败: 重试 {max_retries} 次后仍失败")
                    return []

        return []

    async def _fetch_trending(
        self,
        client: httpx.AsyncClient,
        language: str,
        since: str = "daily",
    ) -> List[CrawlResult]:
        """获取指定语言的 Trending 项目

        Args:
            client: httpx 异步客户端
            language: 编程语言（空字符串表示所有语言）
            since: 时间范围 (daily/weekly/monthly)
        """
        url = self.TRENDING_URL
        if language:
            url = f"{self.TRENDING_URL}/{language}"
        params = {"since": since}

        try:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            html = resp.text
        except httpx.HTTPStatusError as e:
            logger.warning(f"GitHub Trending 返回 {e.response.status_code}: {url}")
            return []
        except Exception as e:
            logger.warning(f"GitHub Trending 请求失败: {e}")
            return []

        # 解析 HTML
        parser = GitHubTrendingParser()
        try:
            parser.feed(html)
        except Exception as e:
            logger.warning(f"GitHub Trending HTML 解析失败: {e}")
            return []

        results = []
        for repo in parser.repos:
            name = repo.get("name", "")
            url_path = repo.get("url", f"https://github.com/{name}")

            # 如果解析器没有从 h2 提取到名字，从 URL 推断
            if not name and url_path:
                name = url_path.replace("https://github.com/", "")

            result = CrawlResult(
                source="github_trending",
                category="project",
                title=name,
                url=url_path,
                abstract=repo.get("description", ""),
                authors=[],  # GitHub Trending 不直接显示作者
                keywords=repo.get("topics", []),
                metadata={
                    "full_name": name,
                    "language": repo.get("language", ""),
                    "stars": repo.get("stars", 0),
                    "forks": repo.get("forks", 0),
                    "stars_today": repo.get("stars_today", 0),
                    "since": since,
                },
            )
            results.append(result)

        lang_label = language or "all"
        logger.info(f"GitHub Trending ({lang_label}/{since}): {len(results)} 个项目")
        return results

    def _filter_ai_related(self, results: List[CrawlResult]) -> List[CrawlResult]:
        """筛选 AI 相关项目

        基于项目描述、主题标签和语言判断是否为 AI 相关项目。
        """
        filtered = []
        for r in results:
            text = f"{r.title} {r.abstract} {' '.join(r.keywords)}".lower()
            lang = r.metadata.get("language", "").lower()

            # AI 语言直接通过
            if lang in self.AI_LANGUAGES:
                # 仍然检查一下内容，排除纯 Web 开发等项目
                if any(kw in text for kw in self.AI_KEYWORDS):
                    filtered.append(r)
                    continue

            # 其他语言检查关键词
            if any(kw in text for kw in self.AI_KEYWORDS):
                filtered.append(r)

        return filtered

    async def crawl_and_save(self, db_session=None) -> int:
        """爬取并保存到数据库

        Args:
            db_session: SQLAlchemy 数据库会话

        Returns:
            新增项目数量
        """
        results = await self.crawl()
        if not results:
            return 0

        saved_count = 0
        if db_session:
            from arh.data.models import Project
            from sqlalchemy import select

            for result in results:
                stmt = select(Project).where(Project.uid == result.uid)
                existing = db_session.execute(stmt).scalar_one_or_none()

                if existing:
                    # 更新星标等信息
                    existing.stars = result.metadata.get("stars", 0)
                    existing.forks = result.metadata.get("forks", 0)
                    existing.description = result.abstract
                    existing.extra_info = result.metadata
                    existing.updated_at = datetime.now(timezone.utc)
                else:
                    from arh.processor.classifier import classifier
                    sub_category = classifier.classify_domain(result.title, result.abstract)

                    project = Project(
                        uid=result.uid,
                        name=result.title,
                        url=result.url,
                        description=result.abstract,
                        stars=result.metadata.get("stars", 0),
                        forks=result.metadata.get("forks", 0),
                        language=result.metadata.get("language", ""),
                        tags=result.keywords,
                        source="github_trending",
                        sub_category=sub_category,
                        extra_info=result.metadata,
                        crawled_at=datetime.now(timezone.utc),
                    )
                    db_session.add(project)
                    saved_count += 1

            db_session.commit()
            logger.info(f"GitHub Trending 爬取结果保存: 新增 {saved_count} 个, 更新 {len(results) - saved_count} 个")
        else:
            saved_count = len(results)

        for result in results:
            await event_bus.publish("crawler.new_project", result.to_dict())

        return saved_count
