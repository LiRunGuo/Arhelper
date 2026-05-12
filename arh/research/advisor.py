"""
Topic Research Assistant Module

Provides topic suggestions, research report generation, and gap identification.
Enhanced: automatically searches related papers as reference data, avoiding empty analyses with "no data".
"""

from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


async def _search_papers_for_context(topic: str, limit: int = 5) -> str:
    """Search related papers as reference context

    Args:
        topic: Search topic
        limit: Maximum number of results

    Returns:
        Formatted paper list text
    """
    try:
        from arh.research.recommender import recommender
        papers = await recommender.recommend_papers(query=topic, limit=limit)
        if not papers:
            return "No related papers found at this time"
        parts = []
        for i, p in enumerate(papers[:limit], 1):
            title = p.get("title", "")
            authors = ", ".join(p.get("authors", [])[:3])
            abstract = p.get("abstract", "")[:150]
            url = p.get("url", "")
            parts.append(f"{i}. {title}\n   Authors: {authors}\n   Abstract: {abstract}...\n   Link: {url}")
        return "\n\n".join(parts)
    except Exception as e:
        logger.debug(f"Failed to search reference papers: {e}")
        return "No related papers found at this time"


class TopicAdvisor:
    """Topic Research Advisor

    Automatically searches related papers as reference data, combined with LLM to generate topic suggestions.
    """

    async def suggest(self, topic: str) -> str:
        """Topic suggestion

        Args:
            topic: Preliminary topic direction

        Returns:
            Topic suggestion text
        """
        try:
            from arh.llm.registry import llm_registry
            from arh.llm.prompt import PromptTemplates
            from arh.core.config import get_config

            # First search for related papers as reference
            references = await _search_papers_for_context(topic, limit=5)

            config = get_config()
            provider_cls = llm_registry.get(config.llm.provider)
            if provider_cls:
                provider = provider_cls(config.llm.model_dump())
                prompt = PromptTemplates.render(
                    PromptTemplates.TOPIC_RESEARCH,
                    topic=topic,
                    references=references,
                )
                response = await provider.chat([
                    {"role": "user", "content": prompt}
                ])
                return response.content
        except Exception as e:
            logger.error(f"Topic suggestion generation failed: {e}")

        return "Topic suggestion feature requires LLM to be configured."

    async def generate_report(self, topic: str, format: str = "markdown") -> str:
        """Generate research report

        Args:
            topic: Topic direction
            format: Output format (markdown/word)

        Returns:
            Research report text
        """
        try:
            from arh.llm.registry import llm_registry
            from arh.llm.prompt import PromptTemplates
            from arh.core.config import get_config

            # Search related papers
            papers_text = await _search_papers_for_context(topic, limit=8)

            config = get_config()
            provider_cls = llm_registry.get(config.llm.provider)
            if provider_cls:
                provider = provider_cls(config.llm.model_dump())
                prompt = PromptTemplates.render(
                    PromptTemplates.RESEARCH_REPORT,
                    topic=topic,
                    papers=papers_text,
                    models="No data available",
                    projects="No data available",
                )
                response = await provider.chat([
                    {"role": "user", "content": prompt}
                ])
                return response.content
        except Exception as e:
            logger.error(f"Research report generation failed: {e}")

        return "Research report feature requires LLM to be configured."

    async def identify_gaps(self, field: str) -> str:
        """Identify research gaps

        Args:
            field: Research field

        Returns:
            Gap analysis text
        """
        try:
            from arh.llm.registry import llm_registry
            from arh.core.config import get_config

            # Search for papers in this field as reference
            references = await _search_papers_for_context(field, limit=5)

            config = get_config()
            provider_cls = llm_registry.get(config.llm.provider)
            if provider_cls:
                provider = provider_cls(config.llm.model_dump())
                response = await provider.chat([
                    {"role": "system", "content": "You are a research topic advisor, skilled at identifying research gaps and technical pain points."},
                    {"role": "user", "content": (
                        f"Please analyze the research gaps and technical pain points in the field of {field}, "
                        f"and provide novel topic ideas.\n\n"
                        f"Below are some recent papers in this field as reference:\n{references}"
                    )},
                ])
                return response.content
        except Exception as e:
            logger.error(f"Gap identification failed: {e}")

        return "Gap identification feature requires LLM to be configured."


# Global instance
topic_advisor = TopicAdvisor()
