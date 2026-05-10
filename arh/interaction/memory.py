"""
双层记忆系统

参考 Claude Code 的 Auto Memory + Session Memory 设计，
实现持久化记忆和会话记忆的双层架构。

持久化记忆 (PersistentMemory):
  - 基于 YAML frontmatter 的 .md 文件存储
  - 分为 user/feedback/project/reference 四种类型
  - MEMORY.md 作为轻量级索引
  - 跨会话持久存在

会话记忆 (SessionMemory):
  - 结构化分区存储当前会话状态
  - 包含工作状态、任务规格、关键结果等
  - 会话结束时清理
  - 用于对话压缩恢复

记忆检索:
  - 索引层始终加载（MEMORY.md）
  - 关键词匹配 + 可选 LLM 语义选择
  - 记忆新鲜度标注（>1天添加过期提醒）
"""

import os
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from arh.core.logger import get_logger

logger = get_logger(__name__)


# ---- 记忆安全校验 ----

# 注入/劫持/渗透模式
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(previous|above|all)\s+instructions", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+a", re.IGNORECASE),
    re.compile(r"system\s*:\s*", re.IGNORECASE),
    re.compile(r"<\|im_start\|>", re.IGNORECASE),
    re.compile(r"\[INST\]", re.IGNORECASE),
    re.compile(r"forget\s+(everything|all|previous)", re.IGNORECASE),
    re.compile(r"new\s+instructions?\s*:", re.IGNORECASE),
    re.compile(r"disregard\s+(previous|above|all)", re.IGNORECASE),
    re.compile(r"override\s+(previous|default|system)", re.IGNORECASE),
]

# 不可见 Unicode 字符
_INVISIBLE_UNICODE_PATTERN = re.compile(
    r"[\u200b-\u200f\u2028-\u202f\u2060-\u206f\ufeff\u00ad]"
)

# 数据渗透模式（防止记忆中包含 API key 等敏感信息）
_EXFILTRATION_PATTERNS = [
    re.compile(r"(sk-[a-zA-Z0-9]{20,})", re.IGNORECASE),  # OpenAI keys
    re.compile(r"(AKIA[A-Z0-9]{16})", re.IGNORECASE),       # AWS keys
    re.compile(r"(ghp_[a-zA-Z0-9]{36})", re.IGNORECASE),    # GitHub tokens
]


def validate_memory_content(content: str) -> Tuple[bool, str]:
    """校验记忆内容安全性

    Returns:
        (is_safe, reason) — is_safe=True 表示安全，reason 描述问题
    """
    if not content or not content.strip():
        return False, "内容为空"

    # 检查注入模式
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(content):
            return False, f"疑似 prompt 注入: 匹配 {pattern.pattern[:50]}"

    # 检查不可见 Unicode
    if _INVISIBLE_UNICODE_PATTERN.search(content):
        return False, "包含不可见 Unicode 字符"

    # 检查数据渗透
    for pattern in _EXFILTRATION_PATTERNS:
        match = pattern.search(content)
        if match:
            # 替换敏感信息
            masked = match.group(1)[:4] + "..." + match.group(1)[-4:]
            return False, f"疑似敏感信息: {masked}"

    return True, ""


# ---- 记忆类型 ----

class MemoryType(str, Enum):
    USER = "user"
    FEEDBACK = "feedback"
    PROJECT = "project"
    REFERENCE = "reference"


# ---- 持久化记忆 ----

@dataclass
class MemoryEntry:
    """单条持久化记忆"""
    name: str
    description: str
    type: MemoryType
    content: str
    file_path: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    @property
    def age_days(self) -> int:
        """记忆年龄（天）"""
        if self.updated_at == 0:
            return 0
        return int((time.time() - self.updated_at) / 86400)

    @property
    def freshness_note(self) -> str:
        """新鲜度提醒（参考 Claude Code 的 memoryFreshnessNote）"""
        days = self.age_days
        if days > 30:
            return f"[注意: 此记忆已 {days} 天未更新，可能已过时]"
        elif days > 7:
            return f"[此记忆 {days} 天前更新]"
        return ""

    def to_frontmatter_md(self) -> str:
        """转换为 YAML frontmatter 格式的 Markdown"""
        return f"""---
name: {self.name}
description: {self.description}
type: {self.type.value}
---

{self.content}"""

    @classmethod
    def from_frontmatter_md(cls, content: str, file_path: str = "") -> Optional["MemoryEntry"]:
        """从 YAML frontmatter 格式解析"""
        if not content.startswith("---"):
            return None
        parts = content.split("---", 2)
        if len(parts) < 3:
            return None

        frontmatter = parts[1].strip()
        body = parts[2].strip()

        # 简单解析 YAML frontmatter
        meta = {}
        for line in frontmatter.split("\n"):
            if ":" in line:
                key, value = line.split(":", 1)
                meta[key.strip()] = value.strip()

        memory_type = MemoryType.USER
        try:
            memory_type = MemoryType(meta.get("type", "user"))
        except ValueError:
            pass

        mtime = os.path.getmtime(file_path) if file_path and os.path.exists(file_path) else 0

        return cls(
            name=meta.get("name", ""),
            description=meta.get("description", ""),
            type=memory_type,
            content=body,
            file_path=file_path,
            updated_at=mtime,
        )


class PersistentMemory:
    """持久化记忆管理器

    参考 Claude Code 的 Auto Memory 设计：
    - 每条记忆是独立的 .md 文件
    - MEMORY.md 作为索引
    - 支持记忆的新鲜度标注
    """

    # 从配置读取，默认 200 行
    _max_index_lines: int = 200

    @property
    def MAX_INDEX_LINES(self) -> int:
        """MEMORY.md 索引最大行数（从配置读取）"""
        try:
            from arh.core.config import get_config
            config = get_config()
            return config.memory.max_index_lines
        except Exception:
            return self._max_index_lines

    def __init__(self, memory_dir: str = ""):
        # 默认用 ARH_HOME/data/memory；空值 → 动态解析
        if not memory_dir:
            try:
                from arh.core.paths import get_memory_dir
                memory_dir = str(get_memory_dir())
            except Exception:
                memory_dir = "data/memory"
        self.memory_dir = memory_dir
        self._entries: Dict[str, MemoryEntry] = {}
        self._index_content: str = ""

    def init(self) -> None:
        """初始化记忆目录"""
        os.makedirs(self.memory_dir, exist_ok=True)
        self._load_all()

    def _load_all(self) -> None:
        """加载所有记忆文件"""
        self._entries.clear()
        for filename in os.listdir(self.memory_dir):
            if filename.endswith(".md") and filename != "MEMORY.md":
                filepath = os.path.join(self.memory_dir, filename)
                try:
                    with open(filepath, "r", encoding="utf-8") as f:
                        content = f.read()
                    entry = MemoryEntry.from_frontmatter_md(content, filepath)
                    if entry:
                        self._entries[entry.name] = entry
                except Exception as e:
                    logger.debug(f"加载记忆文件失败: {filename}, {e}")

        # 加载索引
        index_path = os.path.join(self.memory_dir, "MEMORY.md")
        if os.path.exists(index_path):
            with open(index_path, "r", encoding="utf-8") as f:
                self._index_content = f.read()

    def save(self, entry: MemoryEntry) -> None:
        """保存记忆（新建或更新）

        写入前会校验内容安全性（注入检测、敏感信息扫描）。
        """
        # 安全校验
        is_safe, reason = validate_memory_content(entry.content)
        if not is_safe:
            logger.warning(f"记忆写入被安全校验拦截: {entry.name} — {reason}")
            return

        # 检查是否有同名记忆可更新
        existing = self._entries.get(entry.name)
        if existing and existing.file_path:
            entry.file_path = existing.file_path
            entry.updated_at = time.time()
        else:
            filename = entry.name.replace(" ", "-").lower() + ".md"
            entry.file_path = os.path.join(self.memory_dir, filename)
            entry.created_at = time.time()
            entry.updated_at = time.time()

        with open(entry.file_path, "w", encoding="utf-8") as f:
            f.write(entry.to_frontmatter_md())

        self._entries[entry.name] = entry
        self._update_index()
        logger.info(f"记忆已保存: {entry.name}")

    def delete(self, name: str) -> None:
        """删除记忆"""
        entry = self._entries.pop(name, None)
        if entry and entry.file_path and os.path.exists(entry.file_path):
            os.remove(entry.file_path)
            self._update_index()
            logger.info(f"记忆已删除: {name}")

    def get(self, name: str) -> Optional[MemoryEntry]:
        """获取指定记忆"""
        return self._entries.get(name)

    def search(self, query: str, top_k: int = 5) -> List[MemoryEntry]:
        """搜索相关记忆（关键词匹配）"""
        query_lower = query.lower()
        scored = []
        for entry in self._entries.values():
            score = 0
            # 名称和描述匹配权重高
            if query_lower in entry.name.lower():
                score += 10
            if query_lower in entry.description.lower():
                score += 5
            if query_lower in entry.content.lower():
                score += 2
            if score > 0:
                scored.append((score, entry))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [entry for _, entry in scored[:top_k]]

    def get_relevant_context(self, query: str = "", max_entries: int = 5) -> str:
        """获取与当前查询相关的记忆上下文"""
        if query:
            entries = self.search(query, top_k=max_entries)
        else:
            # 无查询时返回最近更新的
            entries = sorted(
                self._entries.values(),
                key=lambda e: e.updated_at,
                reverse=True,
            )[:max_entries]

        if not entries:
            return ""

        parts = []
        for entry in entries:
            freshness = entry.freshness_note
            header = f"[{entry.type.value}] {entry.name}"
            if freshness:
                header += f" {freshness}"
            parts.append(f"{header}:\n{entry.content[:500]}")

        return "\n\n".join(parts)

    def _update_index(self) -> None:
        """更新 MEMORY.md 索引"""
        lines = []
        for entry in sorted(self._entries.values(), key=lambda e: e.name):
            line = f"- [{entry.name}]({os.path.basename(entry.file_path)}) — {entry.description}"
            lines.append(line)

        content = "\n".join(lines[:self.MAX_INDEX_LINES])
        index_path = os.path.join(self.memory_dir, "MEMORY.md")
        with open(index_path, "w", encoding="utf-8") as f:
            f.write(content)
        self._index_content = content


# ---- 会话记忆 ----

@dataclass
class SessionMemory:
    """会话记忆

    参考 Claude Code 的 Session Memory 设计：
    结构化分区存储当前会话状态，用于对话压缩恢复。
    """

    session_id: str = ""
    current_task: str = ""
    task_specification: str = ""
    files_and_functions: str = ""
    key_results: str = ""
    errors_and_corrections: str = ""
    learnings: str = ""
    worklog: List[str] = field(default_factory=list)

    def add_worklog_entry(self, entry: str) -> None:
        """添加工作日志"""
        self.worklog.append(f"[{time.strftime('%H:%M')}] {entry}")

    def to_context_string(self) -> str:
        """转换为上下文字符串（用于注入 LLM prompt）"""
        parts = []
        if self.current_task:
            parts.append(f"当前任务: {self.current_task}")
        if self.task_specification:
            parts.append(f"任务规格: {self.task_specification}")
        if self.files_and_functions:
            parts.append(f"相关文件: {self.files_and_functions}")
        if self.key_results:
            parts.append(f"关键结果: {self.key_results}")
        if self.errors_and_corrections:
            parts.append(f"错误与修正: {self.errors_and_corrections}")
        if self.learnings:
            parts.append(f"学习记录: {self.learnings}")
        if self.worklog:
            parts.append("工作日志:\n" + "\n".join(f"  - {entry}" for entry in self.worklog))
        return "\n".join(parts)


# ---- 记忆管理器（统一入口） ----

class MemoryManager:
    """记忆管理器

    统一管理持久化记忆和会话记忆。
    """

    def __init__(self, memory_dir: str = ""):
        # 默认用 ARH_HOME/data/memory
        if not memory_dir:
            try:
                from arh.core.paths import get_memory_dir
                memory_dir = str(get_memory_dir())
            except Exception:
                memory_dir = "data/memory"
        self.persistent = PersistentMemory(memory_dir)
        self._session_memories: Dict[str, SessionMemory] = {}
        self._user_memories: Dict[str, PersistentMemory] = {}

    def init(self) -> None:
        """初始化"""
        self.persistent.init()

    def get_session_memory(self, session_id: str) -> SessionMemory:
        """获取或创建会话记忆"""
        if session_id not in self._session_memories:
            self._session_memories[session_id] = SessionMemory(session_id=session_id)
        return self._session_memories[session_id]

    def get_user_memory(self, user_id: str) -> PersistentMemory:
        """获取用户专属持久化记忆"""
        if user_id not in self._user_memories:
            user_dir = os.path.join(self.persistent.memory_dir, "users", user_id)
            self._user_memories[user_id] = PersistentMemory(user_dir)
            self._user_memories[user_id].init()
        return self._user_memories[user_id]

    def get_relevant_context(self, query: str = "", user_id: str = "") -> str:
        """获取相关记忆上下文（用于 LLM prompt 注入）"""
        parts = []

        # 全局记忆
        global_ctx = self.persistent.get_relevant_context(query)
        if global_ctx:
            parts.append(f"项目记忆:\n{global_ctx}")

        # 用户专属记忆
        if user_id and user_id in self._user_memories:
            user_ctx = self._user_memories[user_id].get_relevant_context(query)
            if user_ctx:
                parts.append(f"用户记忆:\n{user_ctx}")

        return "\n\n".join(parts)


# 全局实例
memory_manager = MemoryManager()
