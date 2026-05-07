"""
MemoryIndex — 记忆索引管理

参考 Claude Code 的 memoryScan 模式：
- 启动时一次性扫 memory 目录
- 每次召回前 lazy check：mtime 变化的文件增量重建索引
- BM25 检索器作为底层
"""

import os
import time
from typing import Dict, List, Optional

from arh.core.logger import get_logger
from arh.interaction.memory_recall import BM25Recaller

logger = get_logger(__name__)


class MemoryIndex:
    """记忆索引（全局单例）"""

    def __init__(self):
        self._memory_dir: Optional[str] = None
        self._recaller: Optional[BM25Recaller] = None
        self._mtimes: Dict[str, float] = {}      # path → mtime
        self._last_scan_time: float = 0.0
        self._scan_interval: float = 30.0          # 至多每 30 秒重扫一次

    def init(self, memory_dir: str) -> None:
        """初始化（应用启动时调用）"""
        self._memory_dir = memory_dir
        self._recaller = BM25Recaller()
        self._rebuild_full()

    def get_recaller(self) -> Optional[BM25Recaller]:
        """获取召回器（自动 lazy 增量更新）"""
        if self._recaller is None:
            return None
        # 限流：最多每 N 秒检查一次
        if time.time() - self._last_scan_time > self._scan_interval:
            self._lazy_update()
        return self._recaller

    def force_refresh(self) -> None:
        """手动强制刷新（如保存新 memory 后）"""
        self._rebuild_full()

    # ---- 内部 ----

    def _scan_files(self) -> List[Dict]:
        """扫描 memory 目录所有 .md 文件，返回 doc list"""
        from arh.interaction.memory import MemoryEntry

        docs = []
        new_mtimes: Dict[str, float] = {}
        if not self._memory_dir or not os.path.isdir(self._memory_dir):
            return docs

        for root, dirs, files in os.walk(self._memory_dir):
            for fname in files:
                if not fname.endswith(".md") or fname == "MEMORY.md":
                    continue
                path = os.path.join(root, fname)
                try:
                    mtime = os.path.getmtime(path)
                    new_mtimes[path] = mtime
                    with open(path, "r", encoding="utf-8") as f:
                        content = f.read()
                    entry = MemoryEntry.from_frontmatter_md(content, path)
                    if entry is None:
                        continue
                    docs.append({
                        "name": entry.name,
                        "description": entry.description,
                        "content": entry.content,
                        "file_path": path,
                        "mtime": mtime,
                        "type": entry.type.value if entry.type else "",
                    })
                except Exception as e:
                    logger.debug(f"扫描记忆文件失败: {path}, {e}")

        self._mtimes = new_mtimes
        return docs

    def _rebuild_full(self) -> None:
        """全量重建索引"""
        if self._recaller is None:
            return
        docs = self._scan_files()
        self._recaller.index_documents(docs)
        self._last_scan_time = time.time()
        logger.info(f"[MemoryIndex] 重建索引：{len(docs)} 篇记忆")

    def _lazy_update(self) -> None:
        """增量检查：若有 mtime 变化就重建（简单实现，全量重建）"""
        # 当前简化：检查文件数量或 mtime 变化就全量重建
        # 真正的增量更新需要 incremental BM25，复杂度高
        try:
            current_paths = set()
            current_mtimes_changed = False
            if self._memory_dir and os.path.isdir(self._memory_dir):
                for root, dirs, files in os.walk(self._memory_dir):
                    for fname in files:
                        if not fname.endswith(".md") or fname == "MEMORY.md":
                            continue
                        path = os.path.join(root, fname)
                        current_paths.add(path)
                        old_mtime = self._mtimes.get(path, 0)
                        new_mtime = os.path.getmtime(path)
                        if new_mtime > old_mtime:
                            current_mtimes_changed = True
                            break

            old_paths = set(self._mtimes.keys())
            if current_paths != old_paths or current_mtimes_changed:
                self._rebuild_full()
            else:
                self._last_scan_time = time.time()
        except Exception as e:
            logger.debug(f"_lazy_update 失败: {e}")


# 全局实例
memory_index = MemoryIndex()
