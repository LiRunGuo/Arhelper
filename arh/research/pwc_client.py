"""
PapersWithCode API 客户端

提供论文搜索、代码仓库和基准测试查询功能。
参考: https://paperswithcode.com/api/v1/

速率限制: 无官方限制，建议 ~1 req/s
"""

from typing import Any, Dict, List, Optional

from arh.research.api_client import AcademicAPIClient
from arh.core.logger import get_logger

logger = get_logger(__name__)


class PapersWithCodeClient(AcademicAPIClient):
    """PapersWithCode API 客户端"""

    source_name = "paperswithcode"
    base_url = "https://paperswithcode.com/api/v1"

    def __init__(self, **kwargs):
        super().__init__(rate_limit=1.0, **kwargs)

    async def search(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        """搜索论文

        Args:
            query: 搜索关键词
            limit: 返回数量

        Returns:
            标准化的论文列表
        """
        url = f"{self.base_url}/search/"
        params = {
            "q": query,
            "limit": min(limit, 50),
        }

        data = await self.get(url, params=params)
        if not data:
            return []

        results = data.get("results", [])
        return [self._normalize_paper(p) for p in results if p]

    async def get_paper(self, paper_id: str) -> Optional[Dict[str, Any]]:
        """获取单篇论文详情

        Args:
            paper_id: PWC 论文 ID (Arxiv ID 格式如 "2106.14840v1")

        Returns:
            标准化的论文信息
        """
        url = f"{self.base_url}/papers/{paper_id}/"
        data = await self.get(url)
        if not data:
            return None
        return self._normalize_paper(data)

    async def get_paper_code(self, paper_id: str) -> List[Dict[str, Any]]:
        """获取论文的代码仓库

        Args:
            paper_id: PWC 论文 ID

        Returns:
            代码仓库列表
        """
        url = f"{self.base_url}/papers/{paper_id}/repositories/"
        data = await self.get(url)
        if not data:
            return []

        results = data.get("results", [])
        return [self._normalize_repository(r) for r in results if r]

    async def get_paper_benchmarks(self, paper_id: str) -> List[Dict[str, Any]]:
        """获取论文的基准测试结果

        Args:
            paper_id: PWC 论文 ID

        Returns:
            基准测试列表
        """
        url = f"{self.base_url}/papers/{paper_id}/benchmarks/"
        data = await self.get(url)
        if not data:
            return []

        results = data.get("results", [])
        return [self._normalize_benchmark(r) for r in results if r]

    async def search_with_code(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """搜索论文并附带代码和基准信息

        便捷方法：搜索论文后为每篇论文获取代码仓库信息。

        Args:
            query: 搜索关键词
            limit: 返回数量

        Returns:
            带代码仓库信息的论文列表
        """
        papers = await self.search(query=query, limit=limit)

        for paper in papers:
            paper_id = paper.get("paper_id", "")
            if paper_id:
                try:
                    repos = await self.get_paper_code(paper_id)
                    paper["repositories"] = repos
                except Exception as e:
                    logger.debug(f"获取论文 {paper_id} 代码失败: {e}")
                    paper["repositories"] = []

                try:
                    benchmarks = await self.get_paper_benchmarks(paper_id)
                    paper["benchmarks"] = benchmarks
                except Exception as e:
                    logger.debug(f"获取论文 {paper_id} 基准测试失败: {e}")
                    paper["benchmarks"] = []

        return papers

    def _normalize_paper(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        """标准化 PWC 论文数据为统一格式"""
        return {
            "title": raw.get("title", ""),
            "url": raw.get("url_pdf", "") or raw.get("url_abs", "") or "",
            "paper_id": raw.get("id", ""),
            "abstract": raw.get("abstract", "") or "",
            "published": raw.get("published", ""),
            "authors": [a.get("name", "") for a in (raw.get("authors", []) or []) if isinstance(a, dict)],
            "area": raw.get("area", "") or "",
            "tasks": [t.get("name", "") for t in (raw.get("tasks", []) or []) if isinstance(t, dict)],
            "repositories": [],
            "benchmarks": [],
            "source": "paperswithcode",
        }

    def _normalize_repository(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        """标准化代码仓库数据"""
        return {
            "name": raw.get("name", "") or raw.get("url", "").split("/")[-1] if raw.get("url") else "",
            "url": raw.get("url", ""),
            "stars": raw.get("stars", 0) or 0,
            "framework": raw.get("framework", ""),
            "description": raw.get("description", "") or "",
            "is_official": raw.get("is_official", False),
        }

    def _normalize_benchmark(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        """标准化基准测试数据"""
        dataset = raw.get("dataset", {})
        task = raw.get("task", "")
        metric = raw.get("metric", "")

        return {
            "name": raw.get("name", ""),
            "dataset": dataset.get("name", "") if isinstance(dataset, dict) else str(dataset),
            "metric": metric if isinstance(metric, str) else str(metric),
            "task": task if isinstance(task, str) else str(task),
            "value": raw.get("value"),
        }


# 全局单例
_pwc_client: Optional[PapersWithCodeClient] = None


def get_pwc_client() -> PapersWithCodeClient:
    """获取 PapersWithCode 客户端单例"""
    global _pwc_client
    if _pwc_client is None:
        _pwc_client = PapersWithCodeClient()
    return _pwc_client
