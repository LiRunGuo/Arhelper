"""
文献综述辅助tool

对指定主题进row多源search，按引用数/年份sort，
按主题聚class，generate结构化综述报告。
"""

from typing import Any, Dict, List

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "Generate literature review for a specified academic topic.\n"
    "Input research topic and time range, returns a list of key papers classified by topic and trend analysis.\n"
    "Use this tool when user needs 'review X field', 'latest progress in X field', or 'what important work exists in X direction'.\n"
)


class LiteratureReviewTool(BaseTool):
    concurrency_class = "parallel_safe"

    @property
    def name(self) -> str:
        return "literature_review"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "description": "Research topic (e.g. 'large language model', 'contrastive learning')",
                },
                "years": {
                    "type": "integer",
                    "description": "Search papers from recent years, default 3 years",
                },
                "max_papers": {
                    "type": "integer",
                    "description": "Maximum number of papers, default 15, max 30",
                },
            },
            "required": ["topic"],
        }

    def get_timeout(self) -> float:
        return 60.0

    def get_display_summary(self) -> str:
        return "generate文献综述"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        topic = self._require_str(kwargs, "topic", "topic")
        years = self._optional_int(kwargs, "years", default=3, min_val=1, max_val=10)
        max_papers = self._optional_int(kwargs, "max_papers", default=15, min_val=5, max_val=30)

        # 中文关key词翻译
        search_query = topic
        try:
            from arh.research.keyword_translator import translate_chinese_keywords
            search_query = translate_chinese_keywords(topic)
        except Exception:
            pass

        # 多源search
        all_papers = []

        # OpenAlex — 学术论文（覆盖面广）
        try:
            from arh.research.openalex_client import get_openalex_client
            oa = get_openalex_client()
            import datetime
            year_from = datetime.datetime.now().year - years
            oa_filters = {"publication_year": f"{year_from}-"}
            works = await oa.search_works(query=search_query, limit=max_papers, filters=oa_filters)
            for w in works:
                all_papers.append({
                    "title": w.get("title", ""),
                    "url": w.get("url", ""),
                    "year": w.get("year"),
                    "citation_count": w.get("citation_count", 0),
                    "venue": w.get("venue", ""),
                    "authors": w.get("authors", [])[:3],  # 最多3位author
                    "fields_of_study": w.get("fields_of_study", []),
                    "oa_status": w.get("oa_status", ""),
                    "source": "openalex",
                })
        except Exception as e:
            logger.debug(f"OpenAlex searchfailed: {e}")

        # Semantic Scholar — TLDR and引用数
        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()
            s2_papers = await s2.search(query=search_query, limit=max_papers // 2)
            for p in s2_papers:
                all_papers.append({
                    "title": p.get("title", ""),
                    "url": p.get("url", ""),
                    "year": p.get("year"),
                    "citation_count": p.get("citation_count", 0),
                    "venue": p.get("venue", ""),
                    "authors": p.get("authors", [])[:3],
                    "tldr": p.get("tldr", ""),
                    "fields_of_study": p.get("fields_of_study", []),
                    "source": "semanticscholar",
                })
        except Exception as e:
            logger.debug(f"S2 searchfailed: {e}")

        if not all_papers:
            return ToolResult.ok(f"未找to关于「{topic}」's论文。请尝试其他关key词。")

        # 去重（按title前缀）
        seen = set()
        unique = []
        for p in all_papers:
            key = p["title"].lower().strip()[:60]
            if key not in seen:
                seen.add(key)
                unique.append(p)

        # 按引用数sort
        unique.sort(key=lambda p: p.get("citation_count", 0), reverse=True)
        papers = unique[:max_papers]

        # 按主题聚class（用 fields_of_study 分组）
        themes = self._cluster_by_theme(papers)

        # 趋势分析
        year_counts = {}
        for p in papers:
            y = p.get("year")
            if y:
                year_counts[y] = year_counts.get(y, 0) + 1
        trend = ""
        if year_counts:
            sorted_years = sorted(year_counts.items())
            peak_year, peak_count = sorted_years[-1] if sorted_years else (None, 0)
            trend = f"论文countfrom {sorted_years[0][0]} 年's {sorted_years[0][1]} 篇增长to {peak_year} 年's {peak_count} 篇"

        # format化output
        formatted_themes = []
        for theme_name, theme_papers in themes.items():
            entries = []
            for i, p in enumerate(theme_papers, 1):
                entry = {
                    "index": i,
                    "title": p["title"],
                    "year": p.get("year"),
                    "citation_count": p.get("citation_count", 0),
                    "venue": p.get("venue", ""),
                    "authors": p.get("authors", []),
                    "tldr": p.get("tldr", ""),
                    "url": p.get("url", ""),
                    "source": p.get("source", ""),
                }
                entries.append(entry)
            formatted_themes.append({
                "theme": theme_name,
                "count": len(theme_papers),
                "papers": entries,
            })

        return ToolResult.ok(
            output=f"关于「{topic}」's文献综述：共 {len(papers)} 篇论文，分为 {len(themes)} 个主题方向。{(' ' + trend + '。') if trend else ''}",
            data={
                "topic": topic,
                "total_papers": len(papers),
                "themes": formatted_themes,
                "trend": trend,
                "year_distribution": year_counts,
            },
        )

    @staticmethod
    def _cluster_by_theme(papers: List[Dict]) -> Dict[str, List[Dict]]:
        """按 fields_of_study 聚class"""
        themes: Dict[str, List[Dict]] = {}
        uncategorized = []

        for p in papers:
            fields = p.get("fields_of_study", [])
            if fields:
                # 取第一个 field 作为主主题
                theme = fields[0] if isinstance(fields[0], str) else str(fields[0])
            else:
                theme = None

            if theme:
                if theme not in themes:
                    themes[theme] = []
                themes[theme].append(p)
            else:
                uncategorized.append(p)

        # 未分class's放入 "其他"
        if uncategorized:
            themes["其他"] = uncategorized

        # 每个主题内按引用数sort
        for theme in themes:
            themes[theme].sort(key=lambda p: p.get("citation_count", 0), reverse=True)

        return themes
