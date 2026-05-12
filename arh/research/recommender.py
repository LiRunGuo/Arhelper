"""
Paper and Resource Recommendation Module

Provides personalized paper recommendations and open-source resource recommendations.
Search strategy: first check local database, then call Arxiv API in real-time if no results found.
"""

import re
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


def extract_keywords(query: str) -> str:
    """Extract search keywords from natural language query

    Remove Chinese directive phrases, keep core terms.
    Example: "帮我搜索一下arxiv上最新的有关Agent Memory的论文" -> "Agent Memory"
    """
    # Remove common Chinese directive words/stop words/modifiers
    cleaned = re.sub(
        r"(请|帮我|帮忙|给我|搜索|查找|找一下|一下|最新|有关|关于|的论文|论文|文章|arxiv|上|在|推荐|一些|相关|地址|内容|信息|详情|详细)",
        " ",
        query,
    )
    # Extract English phrases (consecutive English letters/digits, with hyphens and spaces)
    english_terms = re.findall(r"[A-Za-z][A-Za-z0-9\- ]*[A-Za-z0-9]", cleaned)
    # Chinese stop words
    chinese_stopwords = {
        "帮我", "搜索", "查找", "最新", "有关", "关于", "论文", "文章",
        "推荐", "一些", "相关", "一下", "帮忙", "给我", "还是",
        "地址", "内容", "信息", "详情", "详细",
    }
    # Extract Chinese keywords (2+ characters, after removing stop words)
    chinese_terms = re.findall(r"[\u4e00-\u9fff]{2,}", cleaned)

    keywords = []
    for t in english_terms:
        t = t.strip()
        if t and len(t) >= 2:
            keywords.append(t)
    for t in chinese_terms:
        if t not in chinese_stopwords:
            keywords.append(t)

    if keywords:
        return " ".join(keywords)

    # Fallback: use original query directly (trim whitespace)
    return query.strip()


class Recommender:
    """Paper and Resource Recommender"""

    async def recommend_papers(
        self,
        query: str = "",
        field: str = "",
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        """Recommend papers

        Search strategy:
        1. Search from local database
        2. If no results, call Arxiv API in real-time

        Args:
            query: Search keywords (can be natural language)
            field: Sub-field
            limit: Number of results to return

        Returns:
            List of recommended papers
        """
        logger.info(f"Recommend papers: query={query}, field={field}")
        keywords = extract_keywords(query)
        logger.info(f"Extracted keywords: {keywords}")

        # Translate Chinese terms to improve English API recall
        try:
            from arh.research.keyword_translator import translate_chinese_keywords
            keywords = translate_chinese_keywords(keywords)
            logger.info(f"Translated keywords: {keywords}")
        except ImportError:
            pass

        # 1. First search local database
        results = self._search_local_db(keywords, field, limit)
        if results:
            return results

        # 2. No results in database, call Arxiv API in real-time
        results = await self._search_arxiv_live(keywords, limit)
        return results

    def _search_local_db(
        self, keywords: str, field: str = "", limit: int = 5
    ) -> List[Dict[str, Any]]:
        """Search papers from local database"""
        try:
            from arh.core.config import get_config
            from arh.data.database import DatabaseManager
            from arh.data.repository import PaperRepository

            config = get_config()
            db = DatabaseManager(config.database.model_dump())
            db.create_tables()

            with db.get_session() as session:
                repo = PaperRepository(session)
                # Search for each keyword separately
                terms = keywords.split()
                all_papers = []
                seen_uids = set()

                for term in terms:
                    if len(term) < 2:
                        continue
                    papers = repo.search(query=term, field=field, limit=limit)
                    for p in papers:
                        if p.uid not in seen_uids:
                            seen_uids.add(p.uid)
                            all_papers.append(p)

                if not all_papers:
                    return []

                # Sort by publication date, take top limit
                all_papers.sort(
                    key=lambda p: p.published_at if p.published_at else "", reverse=True
                )
                return [self._paper_to_dict(p) for p in all_papers[:limit]]

        except Exception as e:
            logger.warning(f"Local database search failed: {e}")
            return []

    async def _search_arxiv_live(
        self, keywords: str, limit: int = 5
    ) -> List[Dict[str, Any]]:
        """Call Arxiv API in real-time to search papers

        Arxiv API works best with English keywords,
        so prioritize English term search.
        """
        try:
            import arxiv
        except ImportError:
            logger.warning("arxiv package not installed, cannot search in real-time")
            return []

        try:
            # Extract English and Chinese keywords separately
            english_terms = re.findall(r"[A-Za-z][A-Za-z0-9\-]*", keywords)
            chinese_terms = re.findall(r"[\u4e00-\u9fff]+", keywords)

            if english_terms:
                # Prefer English keywords (Arxiv has best support for English)
                search_query = " AND ".join(f'all:"{t}"' for t in english_terms)
            elif chinese_terms:
                # Try searching with Chinese keywords too
                search_query = " AND ".join(f'all:"{t}"' for t in chinese_terms)
            else:
                return []

            logger.info(f"Arxiv search query: {search_query}")

            search = arxiv.Search(
                query=search_query,
                max_results=limit,
                sort_by=arxiv.SortCriterion.SubmittedDate,
            )

            results = []
            for paper in search.results():
                results.append({
                    "title": paper.title,
                    "url": paper.entry_id,
                    "abstract": paper.summary.replace("\n", " ") if paper.summary else "",
                    "authors": [a.name for a in paper.authors] if paper.authors else [],
                    "published": paper.published.isoformat() if paper.published else "",
                    "pdf_url": paper.pdf_url or "",
                    "categories": list(paper.categories) if paper.categories else [],
                    "source": "arxiv_live",
                })

            logger.info(f"Arxiv real-time search: found {len(results)} papers")

            # If English search has no results and there are Chinese keywords, try Chinese search
            if not results and chinese_terms and english_terms:
                cn_query = " AND ".join(f'all:"{t}"' for t in chinese_terms)
                logger.info(f"English search had no results, trying Chinese search: {cn_query}")
                search = arxiv.Search(
                    query=cn_query,
                    max_results=limit,
                    sort_by=arxiv.SortCriterion.SubmittedDate,
                )
                for paper in search.results():
                    results.append({
                        "title": paper.title,
                        "url": paper.entry_id,
                        "abstract": paper.summary.replace("\n", " ") if paper.summary else "",
                        "authors": [a.name for a in paper.authors] if paper.authors else [],
                        "published": paper.published.isoformat() if paper.published else "",
                        "pdf_url": paper.pdf_url or "",
                        "categories": list(paper.categories) if paper.categories else [],
                        "source": "arxiv_live",
                    })

            return results

        except Exception as e:
            logger.error(f"Arxiv real-time search failed: {e}")
            return []

    def _paper_to_dict(self, paper) -> Dict[str, Any]:
        """Convert Paper ORM object to dictionary"""
        return {
            "title": paper.title,
            "url": paper.url,
            "abstract": paper.abstract or "",
            "authors": paper.authors or [],
            "published": str(paper.published_at) if paper.published_at else "",
            "source": paper.source,
            "sub_category": paper.sub_category or "",
        }

    async def recommend_models(self, task: str = "", limit: int = 5) -> List[Dict[str, Any]]:
        """Recommend open-source models

        Search strategy:
        1. Search task-related benchmarks and models via PapersWithCode
        2. Cross-reference local Model table (if any)
        3. Return sorted model list

        Args:
            task: Task description (e.g., "NLP text classification")
            limit: Number of results to return

        Returns:
            List of recommended models
        """
        logger.info(f"Recommend models: task={task}")

        # Translate Chinese terms
        translated_task = task
        try:
            from arh.research.keyword_translator import translate_chinese_keywords
            translated_task = translate_chinese_keywords(task)
        except ImportError:
            pass

        try:
            from arh.research.pwc_client import get_pwc_client
            pwc = get_pwc_client()
        except ImportError:
            logger.warning("PapersWithCode client unavailable, skipping model recommendation")
            return []

        try:
            # Search for papers related to the task, extract model information
            results = await pwc.search(query=translated_task, limit=limit)
            models = []
            seen_names = set()

            for paper in results:
                paper_id = paper.get("paper_id", "")
                if not paper_id:
                    continue

                # Get code repositories for this paper, extract model information
                try:
                    repos = await pwc.get_paper_code(paper_id)
                except Exception:
                    repos = []

                for repo in repos:
                    name = repo.get("name", "")
                    if not name or name in seen_names:
                        continue
                    seen_names.add(name)

                    models.append({
                        "name": name,
                        "url": repo.get("url", ""),
                        "description": f"From paper: {paper.get('title', '')}",
                        "stars": repo.get("stars", 0),
                        "framework": repo.get("framework", ""),
                        "source": "paperswithcode",
                    })

                if len(models) >= limit:
                    break

            # Try cross-referencing local Model table
            try:
                from arh.core.config import get_config
                from arh.data.database import DatabaseManager
                from sqlalchemy import select, func

                config = get_config()
                db = DatabaseManager(config.database.model_dump())

                with db.get_session() as session:
                    from arh.data.models import Model
                    stmt = select(Model).order_by(Model.stars.desc()).limit(limit)
                    local_models = session.execute(stmt).scalars().all()

                    for m in local_models:
                        if m.name not in seen_names:
                            seen_names.add(m.name)
                            models.append({
                                "name": m.name,
                                "url": m.url or "",
                                "description": m.description or "",
                                "stars": getattr(m, "stars", 0) or 0,
                                "source": "local_db",
                            })
            except (ImportError, Exception) as e:
                logger.debug(f"Local Model table query failed: {e}")

            # Sort by star count descending
            models.sort(key=lambda m: m.get("stars", 0), reverse=True)
            return models[:limit]

        except Exception as e:
            logger.error(f"Model recommendation failed: {e}")
            return []

    async def recommend_projects(self, field: str = "", limit: int = 5) -> List[Dict[str, Any]]:
        """Recommend open-source projects

        Search strategy:
        1. Search domain-related code repositories via PapersWithCode
        2. Cross-reference local Project table (if any)
        3. Return sorted project list

        Args:
            field: Sub-field
            limit: Number of results to return

        Returns:
            List of recommended projects
        """
        logger.info(f"Recommend projects: field={field}")

        # Translate Chinese terms
        translated_field = field
        try:
            from arh.research.keyword_translator import translate_chinese_keywords
            translated_field = translate_chinese_keywords(field)
        except ImportError:
            pass

        try:
            from arh.research.pwc_client import get_pwc_client
            pwc = get_pwc_client()
        except ImportError:
            logger.warning("PapersWithCode client unavailable, skipping project recommendation")
            return []

        try:
            # Search for domain-related papers and code repositories
            query = translated_field or "machine learning"
            results = await pwc.search(query=query, limit=limit)
            projects = []
            seen_urls = set()

            for paper in results:
                paper_id = paper.get("paper_id", "")
                if not paper_id:
                    continue

                try:
                    repos = await pwc.get_paper_code(paper_id)
                except Exception:
                    repos = []

                for repo in repos:
                    url = repo.get("url", "")
                    if not url or url in seen_urls:
                        continue
                    seen_urls.add(url)

                    projects.append({
                        "name": repo.get("name", ""),
                        "url": url,
                        "description": f"From paper: {paper.get('title', '')}",
                        "stars": repo.get("stars", 0),
                        "framework": repo.get("framework", ""),
                        "source": "paperswithcode",
                    })

                if len(projects) >= limit:
                    break

            # Try cross-referencing local Project table
            try:
                from arh.core.config import get_config
                from arh.data.database import DatabaseManager
                from sqlalchemy import select

                config = get_config()
                db = DatabaseManager(config.database.model_dump())

                with db.get_session() as session:
                    from arh.data.models import Project
                    stmt = select(Project).order_by(Project.stars.desc()).limit(limit)
                    local_projects = session.execute(stmt).scalars().all()

                    for p in local_projects:
                        if p.url not in seen_urls:
                            seen_urls.add(p.url)
                            projects.append({
                                "name": p.name,
                                "url": p.url or "",
                                "description": p.description or "",
                                "stars": getattr(p, "stars", 0) or 0,
                                "source": "local_db",
                            })
            except (ImportError, Exception) as e:
                logger.debug(f"Local Project table query failed: {e}")

            # Sort by star count descending
            projects.sort(key=lambda p: p.get("stars", 0), reverse=True)
            return projects[:limit]

        except Exception as e:
            logger.error(f"Project recommendation failed: {e}")
            return []


# Global instance
recommender = Recommender()
