"""
TaskStore — Agent task跟踪持久化

参考 Claude Code 's TaskCreate/Update/List/Get 三件套，
用 SQLite 持久化 Agent 自己拆出来's子task。

数据模型：
- id: 自增integer
- session_id: 关联to哪个会话
- subject: tasktitle（imperative，如 "Run tests"）
- description: 详细description
- active_form: 进row时形式（如 "Running tests"）
- status: pending / in_progress / completed / deleted
- owner: agent 名（默认 default）
- metadata: JSON string（额外数据）
- created_at / updated_at
"""

import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


VALID_STATUS = {"pending", "in_progress", "completed", "deleted"}


@dataclass
class Task:
    id: int
    session_id: str
    subject: str
    description: str = ""
    active_form: str = ""
    status: str = "pending"
    owner: str = "default"
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "subject": self.subject,
            "description": self.description,
            "active_form": self.active_form,
            "status": self.status,
            "owner": self.owner,
            "metadata": self.metadata,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    def to_summary(self) -> str:
        emoji = {
            "pending": "⏳",
            "in_progress": "🔄",
            "completed": "✓",
            "deleted": "✗",
        }.get(self.status, "?")
        return f"#{self.id} {emoji} [{self.status}] {self.subject}"


class TaskStore:
    """task持久化存储（SQLite）"""

    def __init__(self, db_path: str = ""):
        if not db_path:
            try:
                from arh.core.paths import get_data_dir
                db_path = str(get_data_dir() / "tasks.db")
            except Exception:
                db_path = "data/tasks.db"
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    active_form TEXT DEFAULT '',
                    status TEXT DEFAULT 'pending',
                    owner TEXT DEFAULT 'default',
                    metadata TEXT DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)")

    def _row_to_task(self, row: sqlite3.Row) -> Task:
        return Task(
            id=row["id"],
            session_id=row["session_id"],
            subject=row["subject"],
            description=row["description"] or "",
            active_form=row["active_form"] or "",
            status=row["status"],
            owner=row["owner"] or "default",
            metadata=json.loads(row["metadata"] or "{}"),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ---- CRUD ----

    def create(
        self,
        session_id: str,
        subject: str,
        description: str = "",
        active_form: str = "",
        owner: str = "default",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Task:
        now = time.time()
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO tasks (session_id, subject, description, active_form, status, owner, metadata, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?)
                """,
                (
                    session_id, subject, description, active_form,
                    owner, json.dumps(metadata or {}), now, now,
                ),
            )
            task_id = cur.lastrowid

        task = Task(
            id=task_id, session_id=session_id, subject=subject,
            description=description, active_form=active_form, status="pending",
            owner=owner, metadata=metadata or {}, created_at=now, updated_at=now,
        )
        logger.info(f"[TaskStore] createtask #{task_id}: {subject}")
        return task

    def get(self, task_id: int) -> Optional[Task]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            return self._row_to_task(row) if row else None

    def update(
        self,
        task_id: int,
        status: Optional[str] = None,
        subject: Optional[str] = None,
        description: Optional[str] = None,
        active_form: Optional[str] = None,
        owner: Optional[str] = None,
        metadata_merge: Optional[Dict[str, Any]] = None,
    ) -> Optional[Task]:
        task = self.get(task_id)
        if task is None:
            return None

        if status is not None:
            if status not in VALID_STATUS:
                raise ValueError(f"非法 status: {status}")
            task.status = status
        if subject is not None:
            task.subject = subject
        if description is not None:
            task.description = description
        if active_form is not None:
            task.active_form = active_form
        if owner is not None:
            task.owner = owner
        if metadata_merge:
            new_meta = dict(task.metadata)
            new_meta.update(metadata_merge)
            task.metadata = new_meta

        task.updated_at = time.time()
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE tasks SET status=?, subject=?, description=?, active_form=?,
                                 owner=?, metadata=?, updated_at=?
                WHERE id=?
                """,
                (
                    task.status, task.subject, task.description, task.active_form,
                    task.owner, json.dumps(task.metadata), task.updated_at, task_id,
                ),
            )
        logger.info(f"[TaskStore] updatetask #{task_id}: status={task.status}")
        return task

    def list(
        self,
        session_id: Optional[str] = None,
        status: Optional[str] = None,
        include_deleted: bool = False,
        limit: int = 100,
    ) -> List[Task]:
        clauses = []
        params: List[Any] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        elif not include_deleted:
            clauses.append("status != 'deleted'")

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        sql = f"SELECT * FROM tasks {where} ORDER BY id DESC LIMIT ?"
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_task(r) for r in rows]

    def delete(self, task_id: int) -> bool:
        return self.update(task_id, status="deleted") is not None


# globalinstance（databasepath可in应用initialization时调整）
task_store = TaskStore()
