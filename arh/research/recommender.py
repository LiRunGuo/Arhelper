"""
论文与资源推荐模块

提供个性化论文推荐和开源资源推荐。
搜索策略：先查本地数据库，无结果时实时调用 Arxiv API。
"""

import re
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


def extract_keywords(query: str) -> str:
    """从自然语言查询中提取搜索关键词

    去除中文指令性语句，保留核心术语。
    例如: "帮我搜索一下arxiv上最新的有关Agent Memory的论文" -> "Agent Memory"
    """
    # 去除常见中文指令词/停用词/修饰词
    cleaned = re.sub(
        r"(请|帮我|帮忙|给我|搜索|查找|找一下|一下|最新|有关|关于|的论文|论文|文章|arxiv|上|在|推荐|一些|相关|地址|内容|信息|详情|详细)",
        " ",
        query,
    )
    # 提取英文词组（连续的英文字母/数字，含连字符和空格）
    english_terms = re.findall(r"[A-Za-z][A-Za-z0-9\- ]*[A-Za-z0-9]", cleaned)
    # 中文停用词
    chinese_stopwords = {
        "帮我", "搜索", "查找", "最新", "有关", "关于", "论文", "文章",
        "推荐", "一些", "相关", "一下", "帮忙", "给我", "还是",
        "地址", "内容", "信息", "详情", "详细",
    }
    # 提取中文关键词（2字以上，去除停用词后）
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

    # 回退：直接用原始查询（去除首尾空格）
    return query.strip()


class Recommender:
    """论文与资源推荐器"""

    async def recommend_papers(
        self,
        query: str = "",
        field: str = "",
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        """推荐论文

        搜索策略：
        1. 从本地数据库搜索
        2. 无结果时实时调用 Arxiv API

        Args:
            query: 搜索关键词（可以是自然语言）
            field: 细分领域
            limit: 返回数量

        Returns:
            推荐论文列表
        """
        logger.info(f"推荐论文: query={query}, field={field}")
        keywords = extract_keywords(query)
        logger.info(f"提取关键词: {keywords}")

        # 1. 先从本地数据库搜索
        results = self._search_local_db(keywords, field, limit)
        if results:
            return results

        # 2. 数据库无结果，实时调用 Arxiv API
        results = await self._search_arxiv_live(keywords, limit)
        return results

    def _search_local_db(
        self, keywords: str, field: str = "", limit: int = 5
    ) -> List[Dict[str, Any]]:
        """从本地数据库搜索论文"""
        try:
            from arh.core.config import get_config
            from arh.data.database import DatabaseManager
            from arh.data.repository import PaperRepository

            config = get_config()
            db = DatabaseManager(config.database.model_dump())
            db.create_tables()

            with db.get_session() as session:
                repo = PaperRepository(session)
                # 对每个关键词分别搜索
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

                # 按发布时间排序，取前 limit 条
                all_papers.sort(
                    key=lambda p: p.published_at if p.published_at else "", reverse=True
                )
                return [self._paper_to_dict(p) for p in all_papers[:limit]]

        except Exception as e:
            logger.warning(f"本地数据库搜索失败: {e}")
            return []

    async def _search_arxiv_live(
        self, keywords: str, limit: int = 5
    ) -> List[Dict[str, Any]]:
        """实时调用 Arxiv API 搜索论文

        Arxiv API 对英文关键词搜索效果更好，
        因此优先使用英文术语搜索。
        """
        try:
            import arxiv
        except ImportError:
            logger.warning("arxiv 包未安装，无法实时搜索")
            return []

        try:
            # 提取英文和中文关键词分别处理
            english_terms = re.findall(r"[A-Za-z][A-Za-z0-9\-]*", keywords)
            chinese_terms = re.findall(r"[\u4e00-\u9fff]+", keywords)

            if english_terms:
                # 优先用英文关键词搜索（Arxiv 对英文支持最好）
                search_query = " AND ".join(f'all:"{t}"' for t in english_terms)
            elif chinese_terms:
                # 只有中文关键词时也尝试搜索
                search_query = " AND ".join(f'all:"{t}"' for t in chinese_terms)
            else:
                return []

            logger.info(f"Arxiv 搜索查询: {search_query}")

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

            logger.info(f"Arxiv 实时搜索: 找到 {len(results)} 篇论文")

            # 如果英文搜索无结果且还有中文关键词，尝试中文搜索
            if not results and chinese_terms and english_terms:
                cn_query = " AND ".join(f'all:"{t}"' for t in chinese_terms)
                logger.info(f"英文搜索无结果，尝试中文搜索: {cn_query}")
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
            logger.error(f"Arxiv 实时搜索失败: {e}")
            return []

    def _paper_to_dict(self, paper) -> Dict[str, Any]:
        """将 Paper ORM 对象转为字典"""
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
        """推荐开源模型

        Args:
            task: 任务描述（如 "NLP文本分类"）
            limit: 返回数量

        Returns:
            推荐模型列表
        """
        # TODO: 从数据库查询 + LLM 推理
        logger.info(f"推荐模型: task={task}")
        return []

    async def recommend_projects(self, field: str = "", limit: int = 5) -> List[Dict[str, Any]]:
        """推荐开源项目

        Args:
            field: 细分领域
            limit: 返回数量

        Returns:
            推荐项目列表
        """
        # TODO: 从数据库查询
        logger.info(f"推荐项目: field={field}")
        return []


# 全局实例
recommender = Recommender()
