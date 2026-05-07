"""
论文分析工具

调用 PaperAnalyzer 解析论文核心内容。
支持通过 Arxiv API 获取论文摘要和元信息。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "解析论文的核心内容，包含研究方法、实验设计、实验结果、结论。"
    "当用户提供论文链接或需要深入分析论文时使用。"
    "支持 Arxiv 链接自动获取摘要。"
)


class AnalyzeTool(BaseTool):
    concurrency_class = "parallel_safe"

    """论文分析工具

    解析论文的核心内容，包括研究方法、实验设计、结果和结论。
    如果提供了 Arxiv URL，会先通过 Arxiv API 获取论文摘要。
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
                    "description": "论文 URL（如 Arxiv 链接）",
                },
                "title": {
                    "type": "string",
                    "description": "论文标题（可选，有助于更准确的分析）",
                },
                "abstract": {
                    "type": "string",
                    "description": "论文摘要（可选，如有则分析更精确）",
                },
            },
            "required": ["paper_url"],
        }

    def get_timeout(self) -> float:
        return 60.0

    def get_display_summary(self) -> str:
        return "分析论文核心内容"

    async def execute(self, **kwargs) -> ToolResult:
        paper_url = self._require_str(kwargs, "paper_url", "论文链接")
        title = self._optional_str(kwargs, "title")
        abstract = self._optional_str(kwargs, "abstract")

        # 尝试从 Arxiv URL 获取论文信息
        arxiv_info = await self._fetch_arxiv_info(paper_url)
        if arxiv_info:
            if not title:
                title = arxiv_info.get("title", "")
            if not abstract:
                abstract = arxiv_info.get("abstract", "")

        try:
            from arh.research.analyzer import paper_analyzer
            result = await paper_analyzer.analyze(
                paper_url=paper_url, title=title, abstract=abstract
            )

            # 附加元信息
            data = {"paper_url": paper_url, "title": title}
            if arxiv_info:
                data["authors"] = arxiv_info.get("authors", [])
                data["published"] = arxiv_info.get("published", "")
                data["categories"] = arxiv_info.get("categories", [])

            return ToolResult.ok(output=result, data=data)
        except Exception as e:
            logger.error(f"论文分析工具执行失败: {e}", exc_info=True)
            return ToolResult.internal_error(str(e))

    async def _fetch_arxiv_info(self, url: str) -> Dict[str, Any]:
        """从 Arxiv URL 提取论文 ID 并通过 API 获取信息"""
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
            logger.debug("arxiv 包未安装，无法获取论文详情")
        except Exception as e:
            logger.warning(f"获取 Arxiv 论文信息失败: {e}")

        return {}

    @staticmethod
    def _extract_arxiv_id(url: str) -> str:
        """从 Arxiv URL 提取论文 ID

        支持格式：
        - http://arxiv.org/abs/2604.20795v1 → 2604.20795v1
        - https://arxiv.org/abs/2604.20795 → 2604.20795
        - http://arxiv.org/pdf/2604.20795v1 → 2604.20795v1
        """
        import re
        match = re.search(r'arxiv\.org/(?:abs|pdf)/(\d+\.\d+(?:v\d+)?)', url)
        if match:
            return match.group(1)
        match = re.search(r'(\d{4}\.\d{4,5}(?:v\d+)?)', url)
        if match:
            return match.group(1)
        return ""
