"""
前沿动态追踪模块

支持热点推送、趋势分析和定制追踪。
增强：搜索论文获取真实数据，实现 get_hot_topics 和 track_author。
"""

from typing import Any, Dict, List, Optional

from arh.core.events import event_bus
from arh.core.logger import get_logger

logger = get_logger(__name__)


async def _search_papers_for_data(topic: str, limit: int = 10) -> List[Dict[str, Any]]:
    """搜索论文获取数据

    Args:
        topic: 搜索主题
        limit: 最大结果数

    Returns:
        论文信息列表
    """
    try:
        from arh.research.recommender import recommender
        papers = await recommender.recommend_papers(query=topic, limit=limit)
        return papers or []
    except Exception as e:
        logger.debug(f"搜索论文数据失败: {e}")
        return []


class TrendTracker:
    """前沿动态追踪器

    通过搜索论文获取真实数据，分析研究趋势。
    """

    async def get_hot_topics(self, field: str = "", limit: int = 10) -> List[Dict[str, Any]]:
        """获取热点信息

        通过搜索近期论文，按领域聚合提取热点主题。

        Args:
            field: 细分领域（空则返回 AI 通用热点）
            limit: 返回数量

        Returns:
            热点信息列表
        """
        query = field if field else "artificial intelligence"
        papers = await _search_papers_for_data(query, limit=limit)
        if not papers:
            return []

        # 简单聚合：提取标题关键词作为热点
        topics = []
        for p in papers[:limit]:
            topics.append({
                "title": p.get("title", ""),
                "url": p.get("url", ""),
                "abstract": p.get("abstract", "")[:200],
                "authors": p.get("authors", [])[:3],
            })
        return topics

    async def analyze_trend(self, field: str, months: int = 6) -> str:
        """生成趋势分析

        搜索该领域近期论文，结合 LLM 分析趋势。

        Args:
            field: 细分领域
            months: 分析近几个月的数据

        Returns:
            趋势分析文本
        """
        try:
            from arh.llm.registry import llm_registry
            from arh.llm.prompt import PromptTemplates
            from arh.core.config import get_config

            # 搜索该领域论文作为数据源
            papers = await _search_papers_for_data(field, limit=8)
            if papers:
                data_parts = []
                for i, p in enumerate(papers, 1):
                    title = p.get("title", "")
                    abstract = p.get("abstract", "")[:100]
                    data_parts.append(f"{i}. {title}: {abstract}...")
                data_text = "\n".join(data_parts)
            else:
                data_text = "暂未搜索到相关论文数据"

            config = get_config()
            provider_cls = llm_registry.get(config.llm.provider)
            if provider_cls:
                provider = provider_cls(config.llm.model_dump())
                prompt = PromptTemplates.render(
                    PromptTemplates.TREND_ANALYSIS,
                    field=field,
                    data=data_text,
                )
                response = await provider.chat([
                    {"role": "user", "content": prompt}
                ])
                return response.content
        except Exception as e:
            logger.error(f"趋势分析失败: {e}")

        return "趋势分析功能需要配置 LLM 后使用。"

    async def track_author(self, author_name: str) -> List[Dict[str, Any]]:
        """追踪指定作者的最新论文

        通过搜索作者名获取近期论文。

        Args:
            author_name: 作者名称

        Returns:
            最新论文列表
        """
        papers = await _search_papers_for_data(f"author:{author_name}", limit=5)
        if not papers:
            logger.info(f"未找到作者 {author_name} 的论文")
            return []

        results = []
        for p in papers:
            results.append({
                "title": p.get("title", ""),
                "url": p.get("url", ""),
                "abstract": p.get("abstract", "")[:200],
                "authors": p.get("authors", [])[:3],
            })
        return results


# 全局实例
trend_tracker = TrendTracker()
