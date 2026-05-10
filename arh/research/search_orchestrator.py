"""
多源搜索编排器

协调多个搜索后端，支持 merge/fallback/race 策略。
"""

import asyncio
from typing import Dict, List, Optional

from arh.research.search_backend import SearchBackend, SearchHit
from arh.core.logger import get_logger

logger = get_logger(__name__)


class SearchOrchestrator:
    """多源搜索编排器"""

    def __init__(self):
        self._backends: Dict[str, SearchBackend] = {}

    def register(self, backend: SearchBackend) -> None:
        """注册搜索后端"""
        self._backends[backend.name] = backend
        logger.debug(f"注册搜索后端: {backend.name} (priority={backend.priority})")

    def unregister(self, name: str) -> None:
        """注销搜索后端"""
        self._backends.pop(name, None)

    @property
    def available_backends(self) -> List[str]:
        """返回已注册的后端名称列表（按优先级排序）"""
        return [b.name for b in sorted(self._backends.values(), key=lambda b: b.priority)]

    async def search(
        self,
        query: str,
        backends: Optional[List[str]] = None,
        limit: int = 10,
        strategy: str = "merge",
        **filters,
    ) -> List[SearchHit]:
        """执行多源搜索

        Args:
            query: 搜索关键词
            backends: 指定后端列表（None=全部已注册）
            limit: 返回数量
            strategy: "merge"(并行合并) | "fallback"(顺序回退) | "race"(竞速)
            filters: 额外过滤参数（year, field 等）

        Returns:
            去重后的 SearchHit 列表
        """
        if not self._backends:
            return []

        # 确定要使用的后端
        if backends:
            selected = [self._backends[n] for n in backends if n in self._backends]
        else:
            selected = sorted(self._backends.values(), key=lambda b: b.priority)

        if not selected:
            return []

        if strategy == "merge":
            results = await self._search_merge(query, selected, limit, **filters)
        elif strategy == "fallback":
            results = await self._search_fallback(query, selected, limit, **filters)
        elif strategy == "race":
            results = await self._search_race(query, selected, limit, **filters)
        else:
            results = await self._search_fallback(query, selected, limit, **filters)

        # 去重
        results = self._deduplicate(results)
        return results[:limit]

    async def _search_merge(
        self, query: str, backends: List[SearchBackend], limit: int, **filters,
    ) -> List[SearchHit]:
        """并行搜索所有后端，合并结果"""
        tasks = [b.search(query, limit=limit, **filters) for b in backends]
        results_list = await asyncio.gather(*tasks, return_exceptions=True)

        all_hits = []
        for i, result in enumerate(results_list):
            if isinstance(result, Exception):
                logger.debug(f"后端 {backends[i].name} 搜索失败: {result}")
                continue
            all_hits.extend(result)

        # 按引用数排序（高引用优先）
        all_hits.sort(key=lambda h: h.citation_count, reverse=True)
        return all_hits

    async def _search_fallback(
        self, query: str, backends: List[SearchBackend], limit: int, **filters,
    ) -> List[SearchHit]:
        """按优先级顺序搜索，结果够了就停"""
        all_hits = []
        for backend in backends:
            try:
                hits = await backend.search(query, limit=limit - len(all_hits), **filters)
                all_hits.extend(hits)
                if len(all_hits) >= limit:
                    break
            except Exception as e:
                logger.debug(f"后端 {backend.name} 搜索失败: {e}")
                continue
        return all_hits

    async def _search_race(
        self, query: str, backends: List[SearchBackend], limit: int, **filters,
    ) -> List[SearchHit]:
        """竞速搜索，谁先返回用谁的"""
        if not backends:
            return []

        winner = asyncio.Event()
        result_holder: List[List[SearchHit]] = []

        async def _race_search(backend: SearchBackend):
            try:
                hits = await backend.search(query, limit=limit, **filters)
                if not winner.is_set():
                    result_holder.append(hits)
                    winner.set()
            except Exception:
                pass

        tasks = [asyncio.create_task(_race_search(b)) for b in backends]
        try:
            await asyncio.wait_for(winner.wait(), timeout=15.0)
        except asyncio.TimeoutError:
            pass

        # 取消剩余任务
        for t in tasks:
            t.cancel()

        return result_holder[0] if result_holder else []

    @staticmethod
    def _deduplicate(hits: List[SearchHit]) -> List[SearchHit]:
        """按标题去重"""
        seen = set()
        unique = []
        for h in hits:
            key = h.title.lower().strip()[:60]
            if key not in seen:
                seen.add(key)
                unique.append(h)
        return unique


# 全局单例
search_orchestrator = SearchOrchestrator()


def init_search_orchestrator() -> SearchOrchestrator:
    """初始化搜索编排器（注册所有可用后端）"""
    from arh.research.search_backend import (
        ArxivSearchBackend, S2SearchBackend,
        OpenAlexSearchBackend, DBLPSearchBackend, LocalDBSearchBackend,
    )

    # 按优先级注册
    search_orchestrator.register(LocalDBSearchBackend())
    search_orchestrator.register(ArxivSearchBackend())
    search_orchestrator.register(S2SearchBackend())
    search_orchestrator.register(OpenAlexSearchBackend())
    search_orchestrator.register(DBLPSearchBackend())

    logger.info(f"搜索编排器已初始化: {search_orchestrator.available_backends}")
    return search_orchestrator
