"""
引用图谱遍历

基于 Semantic Scholar API 实现多跳引用链追踪。
"""

from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


class CitationGraph:
    """引用图谱遍历器

    通过 S2 API 实现多跳引用链追踪。
    direction:
        - "forward": 谁引用了这篇论文（citations）
        - "backward": 这篇论文引用了谁（references）
        - "both": 双向
    """

    def __init__(self, max_depth: int = 2, max_per_hop: int = 10):
        self._max_depth = max_depth
        self._max_per_hop = max_per_hop

    async def get_citation_chain(
        self,
        paper_id: str,
        depth: int = 0,
        direction: str = "forward",
    ) -> List[Dict[str, Any]]:
        """获取多跳引用链

        Args:
            paper_id: 论文标识符
            depth: 遍历深度（默认 0 = 仅直接引用）
            direction: "forward"(谁引用了我) / "backward"(我引用了谁) / "both"
        """
        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()
        except ImportError:
            logger.debug("semanticscholar 包未安装，无法遍历引用图谱")
            return []

        visited = set()
        chain = []

        async def _traverse(pid: str, current_depth: int):
            if current_depth > depth or pid in visited:
                return
            visited.add(pid)

            # 获取引用/参考文献
            if direction in ("forward", "both"):
                citations = await s2.get_citations(pid, limit=self._max_per_hop)
                for c in citations:
                    c["depth"] = current_depth
                    c["direction"] = "forward"
                    chain.append(c)
                    if current_depth < depth:
                        await _traverse(c.get("s2_id", ""), current_depth + 1)

            if direction in ("backward", "both"):
                references = await s2.get_references(pid, limit=self._max_per_hop)
                for r in references:
                    r["depth"] = current_depth
                    r["direction"] = "backward"
                    chain.append(r)
                    if current_depth < depth:
                        await _traverse(r.get("s2_id", ""), current_depth + 1)

        await _traverse(paper_id, 0)
        return chain

    async def find_common_ancestors(
        self, paper_ids: List[str], max_depth: int = 1,
    ) -> List[Dict[str, Any]]:
        """查找多篇论文的共同引用祖先

        找到多篇论文都引用的论文（高影响力参考文献）。
        """
        try:
            from arh.research.s2_client import get_s2_client
            s2 = get_s2_client()
        except ImportError:
            return []

        # 获取每篇论文的引用
        ref_sets = []
        all_refs = {}

        for pid in paper_ids[:5]:  # 最多 5 篇
            refs = await s2.get_references(pid, limit=50)
            ref_ids = set()
            for r in refs:
                s2_id = r.get("s2_id", "")
                if s2_id:
                    ref_ids.add(s2_id)
                    all_refs[s2_id] = r
            ref_sets.append(ref_ids)

        if not ref_sets:
            return []

        # 取交集
        common = ref_sets[0]
        for s in ref_sets[1:]:
            common &= s

        # 返回共同祖先
        results = []
        for s2_id in sorted(common)[:20]:
            ref = all_refs[s2_id]
            ref["common_count"] = sum(1 for s in ref_sets if s2_id in s)
            results.append(ref)

        # 按共同出现次数排序
        results.sort(key=lambda r: r.get("common_count", 0), reverse=True)
        return results


# 全局单例
citation_graph = CitationGraph()
