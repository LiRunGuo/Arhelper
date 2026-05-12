"""
论文分析tool

call PaperAnalyzer parse论文核心内容。
support Arxiv URL、DOI、Semantic Scholar URL 自动get摘要and元info。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "Parse the core content of a paper, including research methods, experimental design, experimental results, and conclusions.\n"
    "Use when user provides a paper link or needs in-depth paper analysis.\n"
    "Supports Arxiv links, DOI, Semantic Scholar URL to automatically get abstracts and metadata.\n"
)


class AnalyzeTool(BaseTool):
    concurrency_class = "parallel_safe"

    """论文分析tool

    parse论文's核心内容，包括研究method、实验设计、结果and结论。
    support Arxiv URL、DOI、Semantic Scholar URL 自动get摘要and引用info。
    """

    @property
    def name(self) -> str:
        return "analyze_paper"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "paper_url": {
                    "type": "string",
                    "description": "Paper URL or identifier (Arxiv link, DOI, S2 link all acceptable)",
                },
                "title": {
                    "type": "string",
                    "description": "Paper title (optional, helps with more accurate analysis)",
                },
                "abstract": {
                    "type": "string",
                    "description": "Paper abstract (optional, if provided analysis will be more accurate)",
                },
            },
            "required": ["paper_url"],
        }

    def get_timeout(self) -> float:
        return 60.0

    def get_display_summary(self) -> str:
        return "分析论文核心内容"

    async def execute(self, **kwargs) -> ToolResult:
        paper_url = self._require_str(kwargs, "paper_url", "paper_url")
        title = self._optional_str(kwargs, "title")
        abstract = self._optional_str(kwargs, "abstract")

        # 1. 尝试from Arxiv URL get论文info
        arxiv_info = await self._fetch_arxiv_info(paper_url)
        if arxiv_info:
            if not title:
                title = arxiv_info.get("title", "")
            if not abstract:
                abstract = arxiv_info.get("abstract", "")

        # 2. 尝试from Semantic Scholar get富化info
        s2_info = await self._fetch_s2_info(paper_url)
        if s2_info:
            if not title:
                title = s2_info.get("title", "")
            if not abstract:
                abstract = s2_info.get("abstract", "")

        # 3. 尝试from DOI getinfo
        doi_info = await self._fetch_doi_info(paper_url)
        if doi_info:
            if not title:
                title = doi_info.get("title", "")

        try:
            from arh.research.analyzer import paper_analyzer
            result = await paper_analyzer.analyze(
                paper_url=paper_url, title=title, abstract=abstract
            )

            # 附加元info
            data = {"paper_url": paper_url, "title": title}
            if arxiv_info:
                data["authors"] = arxiv_info.get("authors", [])
                data["published"] = arxiv_info.get("published", "")
                data["categories"] = arxiv_info.get("categories", [])
            if s2_info:
                data["citation_count"] = s2_info.get("citation_count", 0)
                data["tldr"] = s2_info.get("tldr", "")
                data["venue"] = s2_info.get("venue", "")
                data["s2_id"] = s2_info.get("s2_id", "")
                data["doi"] = s2_info.get("doi", "")
            if doi_info:
                data.setdefault("doi", doi_info.get("doi", ""))

            return ToolResult.ok(output=result, data=data)
        except Exception as e:
            logger.error(f"论文分析toolexecutefailed: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))

    async def _fetch_arxiv_info(self, url: str) -> Dict[str, Any]:
        """from Arxiv URL 提取论文 ID 并通ed API getinfo"""
        arxiv_id = self._extract_arxiv_id(url)
        if not arxiv_id:
            return {}

        try:
            import arxiv

            search = arxiv.Search(id_list=[arxiv_id], max_results=1)
            for paper in search.results():
                return {
                    "title": paper.title,
                    "abstract": paper.summary.replace("\n", " ") if paper.summary else "",
                    "authors": [a.name for a in paper.authors] if paper.authors else [],
                    "published": paper.published.isoformat() if paper.published else "",
                    "categories": list(paper.categories) if paper.categories else [],
                    "pdf_url": paper.pdf_url or "",
                }
        except ImportError:
            logger.debug("arxiv 包未安装，无法get论文详情")
        except Exception as e:
            logger.warning(f"get Arxiv 论文infofailed: {e}")

        return {}

    async def _fetch_s2_info(self, url: str) -> Dict[str, Any]:
        """from Semantic Scholar get论文富化info（引用数、TLDR、venue）"""
        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()
            paper = await s2.get_paper(url)
            if paper:
                return paper
        except ImportError:
            logger.debug("semanticscholar 包未安装，S2 infonot可用")
        except Exception as e:
            logger.debug(f"S2 get论文infofailed: {e}")
        return {}

    async def _fetch_doi_info(self, url: str) -> Dict[str, Any]:
        """from DOI or URL parse DOI 并get Crossref info（Phase 2 实现）"""
        doi = self._extract_doi(url)
        if not doi:
            return {}

        try:
            from arh.research.crossref_client import get_crossref_client
            cr = get_crossref_client()
            work = await cr.get_work(doi)
            if work:
                return {"doi": doi, "title": work.get("title", ""), "venue": work.get("venue", "")}
        except ImportError:
            logger.debug("crossrefapi 包未安装，Crossref infonot可用")
        except Exception as e:
            logger.debug(f"Crossref get论文infofailed: {e}")
        return {}

    @staticmethod
    def _extract_arxiv_id(url: str) -> str:
        """from Arxiv URL 提取论文 ID"""
        import re
        match = re.search(r'arxiv\.org/(?:abs|pdf)/(\d+\.\d+(?:v\d+)?)', url)
        if match:
            return match.group(1)
        match = re.search(r'(\d{4}\.\d{4,5}(?:v\d+)?)', url)
        if match:
            return match.group(1)
        return ""

    @staticmethod
    def _extract_doi(url: str) -> str:
        """from URL orstring中提取 DOI"""
        import re
        # DOI URL: https://doi.org/10.xxxx/yyyy
        match = re.search(r'doi\.org/(10\.\d{4,}/\S+)', url)
        if match:
            return match.group(1)
        # 纯 DOI: 10.xxxx/yyyy
        match = re.search(r'(10\.\d{4,}/\S+)', url)
        if match:
            return match.group(1)
        return ""
