"""
引用format导出tool

将论文元数据导出为 BibTeX/RIS/APA/MLA format，
优先通ed Crossref Content Negotiation get权威format，
回退to本地模板组装。
"""

from typing import Any, Dict

from arh.tools.base import BaseTool, ToolResult
from arh.core.logger import get_logger

logger = get_logger(__name__)

_DESC = (
    "Export paper as citation format (BibTeX/RIS/APA/MLA)."
    "Input paper's DOI or Arxiv ID, return standard citation format text."
    "Use this tool when user needs to 'export citation', 'generate reference', or 'copy BibTeX'."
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
                    "description": "Paper identifier, DOI (e.g. 10.xxxx/yyyy) or Arxiv ID",
                },
                "format": {
                    "type": "string",
                    "description": "Export format: bibtex (default), ris, apa, mla",
                    "enum": ["bibtex", "ris", "apa", "mla"],
                },
            },
            "required": ["paper_id"],
        }

    def get_timeout(self) -> float:
        return 15.0

    def get_display_summary(self) -> str:
        return "导出引用format"

    def is_read_only(self) -> bool:
        return True

    async def execute(self, **kwargs) -> ToolResult:
        paper_id = self._require_str(kwargs, "paper_id", "paper_id")
        fmt = self._optional_str(kwargs, "format") or "bibtex"

        if fmt not in _FORMAT_MAP:
            return ToolResult.input_error(f"Unsupported format: '{fmt}'. Valid formats: bibtex, ris, apa, mla")

        # 提取 DOI and Arxiv ID
        doi = self._extract_doi(paper_id)
        arxiv_id = self._extract_arxiv_id(paper_id)

        # if没有 DOI 但有 Arxiv ID，构造 Arxiv DOI（Crossref 可识别）
        if not doi and arxiv_id:
            doi = f"10.48550/arXiv.{arxiv_id}"

        # 1. 优先通ed Crossref Content Negotiation（需 DOI）
        if doi:
            result_text = await self._crossref_negotiate(doi, fmt)
            if result_text:
                return ToolResult.ok(
                    output=f"已导出 {fmt.upper()} format引用",
                    data={"format": fmt, "doi": doi, "citation": result_text},
                )

        # 2. 回退：S2 get元数据 + 本地模板组装
        if doi or arxiv_id:
            result_text = await self._build_from_metadata(doi, arxiv_id, fmt)
            if result_text:
                pid = doi or f"ARXIV:{arxiv_id}"
                return ToolResult.ok(
                    output=f"已导出 {fmt.upper()} format引用（本地组装）",
                    data={"format": fmt, "paper_id": pid, "citation": result_text},
                )

        return ToolResult.ok(f"无法导出「{paper_id}」's引用format。请提供有效's DOI or Arxiv ID。")

    async def _crossref_negotiate(self, doi: str, fmt: str) -> str:
        """通ed Crossref Content Negotiation get引用format"""
        import httpx
        mime = _FORMAT_MAP.get(fmt, "application/x-bibtex")
        url = f"https://api.crossref.org/works/{doi}/transform"
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.get(url, headers={"Accept": mime})
                if resp.status_code == 200:
                    return resp.text.strip()
        except Exception as e:
            logger.debug(f"Crossref negotiate failed: {e}")
        return ""

    async def _build_from_metadata(self, doi: str, arxiv_id: str, fmt: str) -> str:
        """from S2/OpenAlex/Arxiv 元数据本地组装引用format"""
        meta = {}

        # 1. 尝试 S2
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

        # 2. S2 failed则尝试 OpenAlex
        if not meta.get("title"):
            try:
                from arh.research.openalex_client import get_openalex_client
                oa = get_openalex_client()
                # 用 Arxiv ID 精确筛选
                if arxiv_id:
                    results = await oa.search_works(
                        query="",
                        limit=1,
                        filters={"ids.openalex": f"https://openalex.org/W{arxiv_id}"},
                    )
                    if not results:
                        # 回退totitlesearch
                        results = await oa.search_works(query=f"arxiv {arxiv_id}", limit=1)
                elif doi:
                    results = await oa.search_works(query=doi, limit=1)
                else:
                    results = []
                if results:
                    w = results[0]
                    meta["title"] = w.get("title", "")
                    meta["year"] = w.get("year")
                    meta["venue"] = w.get("venue", "")
                    meta["authors"] = w.get("authors", [])[:5]
            except Exception:
                pass

        # 3. 最终回退：直接from Arxiv 页面parse元数据
        if not meta.get("title") and arxiv_id:
            try:
                import httpx
                async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                    resp = await client.get(f"https://arxiv.org/abs/{arxiv_id}")
                    if resp.status_code == 200:
                        import re
                        text = resp.text
                        title_match = re.search(r'<meta name="citation_title" content="([^"]+)"', text)
                        if title_match:
                            meta["title"] = title_match.group(1)
                        author_matches = re.findall(r'<meta name="citation_author" content="([^"]+)"', text)
                        if author_matches:
                            meta["authors"] = author_matches
                        date_match = re.search(r'<meta name="citation_date" content="([^"]+)"', text)
                        if date_match:
                            date_str = date_match.group(1)
                            year_match = re.search(r'(\d{4})', date_str)
                            if year_match:
                                meta["year"] = int(year_match.group(1))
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
        # 匹配 DOI，允许path中含 / and . ，排除末尾标点
        match = re.search(r'(10\.\d{4,}/[^\s,;!?)]+)', text)
        # 去掉末尾可能catch's标点
        doi = match.group(1).rstrip('.') if match else ""
        return doi

    @staticmethod
    def _extract_arxiv_id(text: str) -> str:
        import re
        # 新format: 2401.12345 (4位.4-5位)
        match = re.search(r'(\d{4}\.\d{4,5}(?:v\d+)?)', text)
        if match:
            return match.group(1)
        # 旧format: cs.AI/0701001 (category/7digits)
        match = re.search(r'([a-z]+\.[A-Z]+/\d{7}(?:v\d+)?)', text, re.IGNORECASE)
        if match:
            return match.group(1)
        # 旧format无子分class: hep-th/9901001
        match = re.search(r'([a-z]+-[a-z]+/\d{7}(?:v\d+)?)', text, re.IGNORECASE)
        return match.group(1) if match else ""
