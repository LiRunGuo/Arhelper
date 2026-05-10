"""
论文富化管道 — 多源元数据合并

流程：
1. 给定论文（含 title 或 DOI 或 Arxiv ID）
2. Crossref 解析 DOI（若无）
3. S2 获取 TLDR + citation_count + references
4. OpenAlex 获取 topics + venue + institutional data
5. Unpaywall 获取 OA PDF URL
6. 合并所有富化数据

参考 pyeuropepmc.PaperEnricher 模式。
"""

import asyncio
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


class PaperEnricher:
    """多源论文富化管道"""

    async def enrich(self, paper_data: Dict[str, Any]) -> Dict[str, Any]:
        """富化单篇论文

        Args:
            paper_data: 至少含 title 或 doi 或 arxiv_id 之一的字典

        Returns:
            合并了所有来源元数据的富化字典
        """
        result = dict(paper_data)
        title = result.get("title", "")
        doi = result.get("doi", "")
        arxiv_id = result.get("arxiv_id", "")

        # 1. 若无 DOI，尝试通过 S2 或 Crossref 解析
        if not doi:
            doi = await self._resolve_doi(title, arxiv_id)
            if doi:
                result["doi"] = doi

        # 并行执行 S2 + OpenAlex + Unpaywall 富化
        s2_task = self._enrich_s2(title, doi, arxiv_id)
        oa_task = self._enrich_openalex(title, doi)
        unpaywall_task = self._enrich_unpaywall(doi)
        crossref_task = self._enrich_crossref(doi)

        results = await asyncio.gather(
            s2_task, oa_task, unpaywall_task, crossref_task,
            return_exceptions=True,
        )

        for r in results:
            if isinstance(r, Exception):
                logger.debug(f"富化步骤失败: {r}")
                continue
            if r:
                # 合并，已有值不被覆盖（尊重显式提供的数据）
                for key, value in r.items():
                    if value and not result.get(key):
                        result[key] = value

        return result

    async def enrich_batch(
        self, papers: List[Dict[str, Any]], max_concurrent: int = 3,
    ) -> List[Dict[str, Any]]:
        """批量富化论文

        Args:
            papers: 论文字典列表
            max_concurrent: 最大并发数（避免触发 API 速率限制）

        Returns:
            富化后的论文列表
        """
        semaphore = asyncio.Semaphore(max_concurrent)

        async def _enrich_with_semaphore(paper):
            async with semaphore:
                return await self.enrich(paper)

        tasks = [_enrich_with_semaphore(p) for p in papers]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        enriched = []
        for i, r in enumerate(results):
            if isinstance(r, Exception):
                logger.warning(f"论文 {i} 富化失败: {r}")
                enriched.append(papers[i])  # 返回原始数据
            else:
                enriched.append(r)
        return enriched

    async def enrich_by_identifier(
        self, identifier: str, id_type: str = "doi",
    ) -> Optional[Dict[str, Any]]:
        """按标识符富化论文

        Args:
            identifier: DOI / Arxiv ID / title
            id_type: "doi" / "arxiv" / "title"
        """
        paper_data = {}
        if id_type == "doi":
            paper_data["doi"] = identifier
        elif id_type == "arxiv":
            paper_data["arxiv_id"] = identifier
        else:
            paper_data["title"] = identifier

        return await self.enrich(paper_data)

    # ---- 内部富化步骤 ----

    async def _resolve_doi(self, title: str, arxiv_id: str) -> str:
        """通过 S2 或 Crossref 解析 DOI"""
        if arxiv_id:
            try:
                from arh.research.s2_client import get_s2_client
                s2 = get_s2_client()
                paper = await s2.get_paper(f"ARXIV:{arxiv_id}", fields="externalIds")
                if paper and paper.get("doi"):
                    return paper["doi"]
            except Exception:
                pass

        if title:
            try:
                from arh.research.openalex_client import get_openalex_client
                oa = get_openalex_client()
                works = await oa.search_works(title, limit=1)
                if works and works[0].get("doi"):
                    return works[0]["doi"]
            except Exception:
                pass

        return ""

    async def _enrich_s2(self, title: str, doi: str, arxiv_id: str) -> Optional[Dict]:
        """从 Semantic Scholar 富化"""
        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()

            # 优先用 DOI 查询
            if doi:
                paper = await s2.get_paper(f"DOI:{doi}")
            elif arxiv_id:
                paper = await s2.get_paper(f"ARXIV:{arxiv_id}")
            elif title:
                results = await s2.search(title, limit=1)
                paper = results[0] if results else None
            else:
                return None

            if not paper:
                return None

            return {
                "s2_id": paper.get("s2_id", ""),
                "citation_count": paper.get("citation_count", 0),
                "reference_count": paper.get("reference_count", 0),
                "tldr": paper.get("tldr", ""),
                "venue": paper.get("venue", ""),
                "fields_of_study": paper.get("fields_of_study", []),
                "doi": paper.get("doi", ""),
            }
        except ImportError:
            return None
        except Exception as e:
            logger.debug(f"S2 富化失败: {e}")
            return None

    async def _enrich_openalex(self, title: str, doi: str) -> Optional[Dict]:
        """从 OpenAlex 富化"""
        try:
            from arh.research.openalex_client import get_openalex_client
            oa = get_openalex_client()

            if doi:
                work = await oa.get_work_by_doi(doi)
            elif title:
                works = await oa.search_works(title, limit=1)
                work = works[0] if works else None
            else:
                return None

            if not work:
                return None

            return {
                "openalex_id": work.get("openalex_id", ""),
                "fields_of_study": work.get("fields_of_study", []),
                "venue": work.get("venue", ""),
                "oa_status": work.get("oa_status", ""),
                "oa_pdf_url": work.get("oa_pdf_url", ""),
            }
        except ImportError:
            return None
        except Exception as e:
            logger.debug(f"OpenAlex 富化失败: {e}")
            return None

    async def _enrich_unpaywall(self, doi: str) -> Optional[Dict]:
        """从 Unpaywall 富化 OA 状态"""
        if not doi:
            return None

        try:
            from arh.research.unpaywall_client import get_unpaywall_client
            uw = get_unpaywall_client()
            result = await uw.get_oa_status(doi)
            if not result:
                return None

            data = {
                "oa_status": result.get("oa_status", ""),
                "oa_pdf_url": result.get("oa_url", ""),
            }
            if result.get("is_oa"):
                data["is_oa"] = True
            return data
        except ImportError:
            return None
        except Exception as e:
            logger.debug(f"Unpaywall 富化失败: {e}")
            return None

    async def _enrich_crossref(self, doi: str) -> Optional[Dict]:
        """从 Crossref 富化引用信息"""
        if not doi:
            return None

        try:
            from arh.research.crossref_client import get_crossref_client
            cr = get_crossref_client()
            work = await cr.get_work(doi)
            if not work:
                return None

            return {
                "venue": work.get("venue", ""),
                "reference_count": work.get("reference_count", 0),
                "publisher": work.get("publisher", ""),
            }
        except ImportError:
            return None
        except Exception as e:
            logger.debug(f"Crossref 富化失败: {e}")
            return None


# 全局单例
paper_enricher = PaperEnricher()
