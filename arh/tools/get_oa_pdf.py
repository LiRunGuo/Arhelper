"""
开放get PDF findtool

查询论文's OA statusand免费 PDF URL。
优先使用 Unpaywall，回退to S2 's openAccessPdf。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "Find free PDF download links for papers.\n"
    "Input paper's DOI or Arxiv link, returns open access status and PDF URL.\n"
    "Use this tool when user wants to 'download this paper for free' or 'find the full PDF text'.\n"
)


class GetOaPdfTool(BaseTool):
    concurrency_class = "parallel_safe"

    @property
    def name(self) -> str:
        return "get_oa_pdf"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "paper_id": {
                    "type": "string",
                    "description": "Paper identifier, DOI (e.g. 10.xxxx/yyyy) or Arxiv URL/ID",
                },
            },
            "required": ["paper_id"],
        }

    def get_timeout(self) -> float:
        return 15.0

    def get_display_summary(self) -> str:
        return "find免费 PDF"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        paper_id = self._require_str(kwargs, "paper_id", "paper_id")

        # 提取 DOI
        doi = self._extract_doi(paper_id)
        arxiv_id = self._extract_arxiv_id(paper_id)

        # 1. 优先用 Unpaywall（if有 DOI）
        if doi:
            result = await self._query_unpaywall(doi)
            if result:
                return result

        # 2. 回退to S2 's openAccessPdf
        result = await self._query_s2(doi, arxiv_id, paper_id)
        if result:
            return result

        # 3. Arxiv 's PDF URL
        if arxiv_id:
            return ToolResult.ok(
                output=f"Arxiv 论文可直接下载 PDF",
                data={
                    "paper_id": paper_id,
                    "is_oa": True,
                    "oa_status": "gold",
                    "oa_pdf_url": f"https://arxiv.org/pdf/{arxiv_id}",
                },
            )

        return ToolResult.ok(f"未找to「{paper_id}」's免费 PDF。可能该论文notis开放get。")

    async def _query_unpaywall(self, doi: str) -> ToolResult | None:
        """通ed Unpaywall 查询"""
        try:
            from arh.research.unpaywall_client import get_unpaywall_client
            uw = get_unpaywall_client()
            result = await uw.get_oa_status(doi)
            if result and result.get("is_oa"):
                return ToolResult.ok(
                    output=f"该论文为开放get（{result['oa_status']}）",
                    data={
                        "paper_id": doi,
                        "is_oa": True,
                        "oa_status": result.get("oa_status", ""),
                        "oa_pdf_url": result.get("oa_url", ""),
                    },
                )
        except ImportError:
            pass
        except Exception as e:
            logger.debug(f"Unpaywall 查询failed: {e}")
        return None

    async def _query_s2(self, doi: str, arxiv_id: str, paper_id: str) -> ToolResult | None:
        """通ed S2 查询 OA PDF"""
        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()

            if doi:
                pid = f"DOI:{doi}"
            elif arxiv_id:
                pid = f"ARXIV:{arxiv_id}"
            else:
                pid = paper_id

            paper = await s2.get_paper(pid, fields="openAccessPdf,title")
            if paper and paper.get("oa_pdf_url"):
                return ToolResult.ok(
                    output=f"该论文有开放get PDF",
                    data={
                        "paper_id": paper_id,
                        "is_oa": True,
                        "oa_status": "open",
                        "oa_pdf_url": paper["oa_pdf_url"],
                        "title": paper.get("title", ""),
                    },
                )
        except ImportError:
            pass
        except Exception as e:
            logger.debug(f"S2 OA 查询failed: {e}")
        return None

    @staticmethod
    def _extract_doi(text: str) -> str:
        import re
        match = re.search(r'(10\.\d{4,}/\S+)', text)
        return match.group(1) if match else ""

    @staticmethod
    def _extract_arxiv_id(text: str) -> str:
        import re
        match = re.search(r'(\d{4}\.\d{4,5}(?:v\d+)?)', text)
        return match.group(1) if match else ""
