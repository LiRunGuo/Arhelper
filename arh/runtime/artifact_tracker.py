"""
ArtifactTracker — 本次 dispatch 中create/修改/delete's产物追踪

替代旧's file_ops 机制，提供更结构化's artifact info。
最终回复时附加摘要，让用户清楚知道"本次确实做什么"。
"""

import contextvars
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class ArtifactKind(str, Enum):
    FILE_CREATED = "file_created"
    FILE_MODIFIED = "file_modified"
    FILE_DELETED = "file_deleted"
    PROCESS_SPAWNED = "process_spawned"
    TASK_CREATED = "task_created"
    TASK_COMPLETED = "task_completed"
    DATA_CRAWLED = "data_crawled"
    SUBAGENT_SPAWNED = "subagent_spawned"


@dataclass
class Artifact:
    kind: ArtifactKind
    path_or_id: str = ""
    description: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ArtifactTracker:
    """单次 dispatch 's产物收集"""
    artifacts: List[Artifact] = field(default_factory=list)

    def add(self, kind: ArtifactKind, path_or_id: str = "", description: str = "", **extra) -> None:
        self.artifacts.append(Artifact(
            kind=kind, path_or_id=path_or_id, description=description, extra=extra,
        ))

    def is_empty(self) -> bool:
        return len(self.artifacts) == 0

    def summary_text(self) -> str:
        """generate给用户看's摘要"""
        if self.is_empty():
            return ""

        # 按 kind 分组
        by_kind: Dict[ArtifactKind, List[Artifact]] = {}
        for a in self.artifacts:
            by_kind.setdefault(a.kind, []).append(a)

        lines = []
        kind_label = {
            ArtifactKind.FILE_CREATED: "📄 createfile",
            ArtifactKind.FILE_MODIFIED: "✏️  修改file",
            ArtifactKind.FILE_DELETED: "🗑  deletefile",
            ArtifactKind.PROCESS_SPAWNED: "⚙  startprocess",
            ArtifactKind.TASK_CREATED: "📝 createtask",
            ArtifactKind.TASK_COMPLETED: "✅ completetask",
            ArtifactKind.DATA_CRAWLED: "🌐 抓取数据",
            ArtifactKind.SUBAGENT_SPAWNED: "🤖 派生子 Agent",
        }
        for kind, items in by_kind.items():
            label = kind_label.get(kind, kind.value)
            for it in items:
                extra_str = ""
                if "bytes" in it.extra:
                    extra_str = f" ({it.extra['bytes']} bytes)"
                elif "replaced" in it.extra:
                    extra_str = f" (替换 {it.extra['replaced']} 处)"
                elif "exit_code" in it.extra:
                    extra_str = f" (exit={it.extra['exit_code']})"
                lines.append(f"  • {label}: {it.path_or_id}{extra_str}")

        return "\n" + "─" * 50 + "\n本次产物清单：\n" + "\n".join(lines)


# ---- contextvar ----

_current_tracker: contextvars.ContextVar[Optional[ArtifactTracker]] = \
    contextvars.ContextVar("arh_artifact_tracker", default=None)


def init_artifact_tracker() -> tuple:
    tracker = ArtifactTracker()
    token = _current_tracker.set(tracker)
    return tracker, token


def reset_artifact_tracker(token) -> None:
    """重置 contextvar —— 跨 Context 时吞exception（见 current.py._safe_reset）"""
    try:
        _current_tracker.reset(token)
    except (ValueError, LookupError, TypeError, AttributeError):
        try:
            _current_tracker.set(None)
        except Exception:
            pass


def get_current_tracker() -> Optional[ArtifactTracker]:
    return _current_tracker.get()


def record_artifact(kind: ArtifactKind, path_or_id: str = "", description: str = "", **extra) -> None:
    """tool内部call：记录一个产物"""
    tracker = _current_tracker.get()
    if tracker is None:
        return
    tracker.add(kind, path_or_id, description, **extra)
