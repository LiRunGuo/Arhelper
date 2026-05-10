"""
开放获取 PDF 查找工具

查询论文的 OA 状态和免费 PDF URL。
优先使用 Unpaywall，回退到 S2 的 openAccessPdf。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "查找论文的免费 PDF 下载链接。"
    "输入论文的 DOI 或 Arxiv 链接，返回开放获取状态和 PDF URL。"
    "当用户想「免费下载这篇论文」「找到 PDF 全文」时使用此工具。"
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
                    "description": "论文标识符，DOI（如 10.xxxx/yyyy）或 Arxiv URL/ID",
                },
            },
            "required": ["paper_id"],
        }

    def get_timeout(self) -> float:
        return 15.0

    def get_display_summary(self) -> str:
        return "查找免费 PDF"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        paper_id = self._require_str(kwargs, "paper_id", "论文标识符")

        # 提取 DOI
        doi = self._extract_doi(paper_id)
        arxiv_id = self._extract_arxiv_id(paper_id)

        # 1. 优先用 Unpaywall（如果有 DOI）
        if doi:
            result = await self._query_unpaywall(doi)
            if result:
                return result

        # 2. 回退到 S2 的 openAccessPdf
        result = await self._query_s2(doi, arxiv_id, paper_id)
        if result:
            return result

        # 3. Arxiv 的 PDF URL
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

        return ToolResult.ok(f"未找到「{paper_id}」的免费 PDF。可能该论文不是开放获取。")

    async def _query_unpaywall(self, doi: str) -> ToolResult | None:
        """通过 Unpaywall 查询"""
        try:
            from arh.research.unpaywall_client import get_unpaywall_client
            uw = get_unpaywall_client()
            result = await uw.get_oa_status(doi)
            if result and result.get("is_oa"):
                return ToolResult.ok(
                    output=f"该论文为开放获取（{result['oa_status']}）",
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
            logger.debug(f"Unpaywall 查询失败: {e}")
        return None

    async def _query_s2(self, doi: str, arxiv_id: str, paper_id: str) -> ToolResult | None:
        """通过 S2 查询 OA PDF"""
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
                    output=f"该论文有开放获取 PDF",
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
            logger.debug(f"S2 OA 查询失败: {e}")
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
