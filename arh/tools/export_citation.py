"""
引用格式导出工具

将论文元数据导出为 BibTeX/RIS/APA/MLA 格式，
优先通过 Crossref Content Negotiation 获取权威格式，
回退到本地模板组装。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "将论文导出为引用格式（BibTeX/RIS/APA/MLA）。"
    "输入论文的 DOI 或 Arxiv ID，返回标准引用格式文本。"
    "当用户需要「导出引用」「生成参考文献」「复制 BibTeX」时使用此工具。"
)

# Crossref Content Negotiation MIME types
_FORMAT_MAP = {
    "bibtex": "application/x-bibtex",
    "ris": "application/x-research-info-systems",
    "apa": "text/x-bibliography; style=apa",
    "mla": "text/x-bibliography; style=modern-language-association",
}


class ExportCitationTool(BaseTool):
    concurrency_class = "parallel_safe"

    @property
    def name(self) -> str:
        return "export_citation"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "paper_id": {
                    "type": "string",
                    "description": "论文标识符，DOI（如 10.xxxx/yyyy）或 Arxiv ID",
                },
                "format": {
                    "type": "string",
                    "description": "导出格式: bibtex(默认), ris, apa, mla",
                    "enum": ["bibtex", "ris", "apa", "mla"],
                },
            },
            "required": ["paper_id"],
        }

    def get_timeout(self) -> float:
        return 15.0

    def get_display_summary(self) -> str:
        return "导出引用格式"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        paper_id = self._require_str(kwargs, "paper_id", "论文标识符")
        fmt = self._optional_str(kwargs, "format") or "bibtex"

        if fmt not in _FORMAT_MAP:
            return ToolResult.input_error(f"不支持的格式: {fmt}，可选: bibtex, ris, apa, mla")

        # 提取 DOI
        doi = self._extract_doi(paper_id)
        arxiv_id = self._extract_arxiv_id(paper_id)

        # 1. 优先通过 Crossref Content Negotiation（需 DOI）
        if doi:
            result_text = await self._crossref_negotiate(doi, fmt)
            if result_text:
                return ToolResult.ok(
                    output=f"已导出 {fmt.upper()} 格式引用",
                    data={"format": fmt, "doi": doi, "citation": result_text},
                )

        # 2. 回退：S2 获取元数据 + 本地模板组装
        if doi or arxiv_id:
            result_text = await self._build_from_metadata(doi, arxiv_id, fmt)
            if result_text:
                pid = doi or f"ARXIV:{arxiv_id}"
                return ToolResult.ok(
                    output=f"已导出 {fmt.upper()} 格式引用（本地组装）",
                    data={"format": fmt, "paper_id": pid, "citation": result_text},
                )

        return ToolResult.ok(f"无法导出「{paper_id}」的引用格式。请提供有效的 DOI 或 Arxiv ID。")

    async def _crossref_negotiate(self, doi: str, fmt: str) -> str:
        """通过 Crossref Content Negotiation 获取引用格式"""
        import httpx
        mime = _FORMAT_MAP.get(fmt, "application/x-bibtex")
        url = f"https://api.crossref.org/works/{doi}/transform"
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.get(url, headers={"Accept": mime})
                if resp.status_code == 200:
                    return resp.text.strip()
        except Exception as e:
            logger.debug(f"Crossref negotiate 失败: {e}")
        return ""

    async def _build_from_metadata(self, doi: str, arxiv_id: str, fmt: str) -> str:
        """从 S2/OpenAlex 元数据本地组装引用格式"""
        meta = {}

        # S2 获取元数据
        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()
            pid = f"DOI:{doi}" if doi else f"ARXIV:{arxiv_id}"
            paper = await s2.get_paper(pid, fields="title,authors,year,venue,externalIds")
            if paper:
                meta["title"] = paper.get("title", "")
                meta["year"] = paper.get("year")
                meta["venue"] = paper.get("venue", "")
                authors = paper.get("authors", [])
                if isinstance(authors, list):
                    meta["authors"] = [a.get("name", "") for a in authors if isinstance(a, dict)]
        except Exception:
            pass

        if not meta.get("title"):
            return ""

        if fmt == "bibtex":
            return self._build_bibtex(meta, doi, arxiv_id)
        elif fmt == "ris":
            return self._build_ris(meta, doi)
        elif fmt in ("apa", "mla"):
            return self._build_text_citation(meta, fmt)

        return ""

    def _build_bibtex(self, meta: dict, doi: str, arxiv_id: str) -> str:
        """组装 BibTeX"""
        key = meta.get("authors", ["Unknown"])[0].split()[-1].lower() if meta.get("authors") else "unknown"
        year = meta.get("year", "n.d.")
        key = f"{key}{year}"

        authors_str = " and ".join(meta.get("authors", []))

        lines = [f"@article{{{key},"]
        lines.append(f"  title = {{{meta.get('title', '')}}},")
        if authors_str:
            lines.append(f"  author = {{{authors_str}}},")
        if year:
            lines.append(f"  year = {{{year}}},")
        if meta.get("venue"):
            lines.append(f"  journal = {{{meta['venue']}}},")
        if doi:
            lines.append(f"  doi = {{{doi}}},")
        if arxiv_id:
            lines.append(f"  eprint = {{{arxiv_id}}},")
            lines.append(f"  archivePrefix = {{arXiv}},")
        lines.append("}")
        return "\n".join(lines)

    def _build_ris(self, meta: dict, doi: str) -> str:
        """组装 RIS"""
        lines = ["TY  - JOUR"]
        lines.append(f"TI  - {meta.get('title', '')}")
        for author in meta.get("authors", []):
            parts = author.split()
            if len(parts) >= 2:
                lines.append(f"AU  - {parts[-1]}, {' '.join(parts[:-1])}")
            else:
                lines.append(f"AU  - {author}")
        if meta.get("year"):
            lines.append(f"PY  - {meta['year']}")
        if meta.get("venue"):
            lines.append(f"JO  - {meta['venue']}")
        if doi:
            lines.append(f"DO  - {doi}")
        lines.append("ER  - ")
        return "\n".join(lines)

    def _build_text_citation(self, meta: dict, style: str) -> str:
        """组装 APA/MLA 文本引用"""
        authors = meta.get("authors", [])
        year = meta.get("year", "")
        title = meta.get("title", "")
        venue = meta.get("venue", "")

        if style == "apa":
            # Author, A. A. (Year). Title. Journal.
            author_str = ", ".join(authors[:-1]) + ", & " + authors[-1] if len(authors) > 1 else (authors[0] if authors else "")
            parts = [f"{author_str} ({year}). {title}."];
            if venue:
                parts.append(f" *{venue}*.")
            return " ".join(parts)
        else:  # mla
            # Author. "Title." Journal, Year.
            author_str = authors[0] if authors else ""
            parts = [f'{author_str}. "{title}."']
            if venue:
                parts.append(f" *{venue}*,")
            if year:
                parts.append(f" {year}.")
            return " ".join(parts)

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
