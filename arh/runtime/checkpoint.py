"""
Checkpoint — Agent 长taskstatus快照withresume

设计原则（简化）：
- 每complete N 个 tool_call or N 个 turn 自动 snapshot 一次
- 快照写to SQLite（with task_store 同库orisolatedfile均可）
- 每次快照覆盖该 task_id 's最新version（not保留历史）
- 只快照 LLM messages columntable + turn 计数（够用就row）

resume方式：
- 用 task_id 找to最新 snapshot → load messages → in AgentLoop 中续跑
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


@dataclass
class Snapshot:
    """Agent execute快照"""
    task_id: int
    runtime_id: str
    session_id: str
    turn: int = 0
    tool_calls_made: int = 0
    messages: List[Dict[str, Any]] = field(default_factory=list)
    extra: Dict[str, Any] = field(default_factory=dict)
    saved_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "runtime_id": self.runtime_id,
            "session_id": self.session_id,
            "turn": self.turn,
            "tool_calls_made": self.tool_calls_made,
            "messages_count": len(self.messages),
            "saved_at": self.saved_at,
            "extra": self.extra,
        }


class CheckpointStore:
    """快照持久化（SQLite，每 task_id 仅保留最新一条）"""

    def __init__(self, db_path: str = ""):
        if not db_path:
            try:
                from arh.core.paths import get_data_dir
                db_path = str(get_data_dir() / "checkpoints.db")
            except Exception:
                db_path = "data/checkpoints.db"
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
                CREATE TABLE IF NOT EXISTS checkpoints (
                    task_id INTEGER PRIMARY KEY,
                    runtime_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    turn INTEGER DEFAULT 0,
                    tool_calls_made INTEGER DEFAULT 0,
                    messages TEXT NOT NULL,
                    extra TEXT DEFAULT '{}',
                    saved_at REAL NOT NULL
                )
            """)

    def save(self, snapshot: Snapshot) -> None:
        snapshot.saved_at = time.time()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO checkpoints
                  (task_id, runtime_id, session_id, turn, tool_calls_made, messages, extra, saved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot.task_id, snapshot.runtime_id, snapshot.session_id,
                    snapshot.turn, snapshot.tool_calls_made,
                    json.dumps(snapshot.messages, ensure_ascii=False),
                    json.dumps(snapshot.extra, ensure_ascii=False),
                    snapshot.saved_at,
                ),
            )
        logger.debug(
            f"[Checkpoint] saved task_id={snapshot.task_id} "
            f"turn={snapshot.turn} msgs={len(snapshot.messages)}"
        )

    def load(self, task_id: int) -> Optional[Snapshot]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM checkpoints WHERE task_id = ?", (task_id,),
            ).fetchone()
        if row is None:
            return None
        return Snapshot(
            task_id=row["task_id"],
            runtime_id=row["runtime_id"],
            session_id=row["session_id"],
            turn=row["turn"],
            tool_calls_made=row["tool_calls_made"],
            messages=json.loads(row["messages"]),
            extra=json.loads(row["extra"] or "{}"),
            saved_at=row["saved_at"],
        )

    def list_recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT task_id, runtime_id, session_id, turn, tool_calls_made, saved_at FROM checkpoints ORDER BY saved_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "task_id": r["task_id"], "runtime_id": r["runtime_id"],
                "session_id": r["session_id"], "turn": r["turn"],
                "tool_calls_made": r["tool_calls_made"],
                "saved_at": r["saved_at"],
                "saved_at_iso": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["saved_at"])),
            } for r in rows
        ]

    def delete(self, task_id: int) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM checkpoints WHERE task_id = ?", (task_id,))
            return cur.rowcount > 0


# globalinstance
checkpoint_store = CheckpointStore()


# ---- AgentLoop 集成辅助 ----

def make_compact_with_checkpoint(
    task_id: int,
    runtime_id: str,
    session_id: str,
    save_every_n_turns: int = 3,
    inner_compact: Optional[Any] = None,
):
    """构造一个 compact_callback，封装"自动快照 + optionalcompress"

    用法：
        loop = AgentLoop(
            ...,
            compact_callback=make_compact_with_checkpoint(
                task_id=42, runtime_id='default', session_id='cli:u:u',
                save_every_n_turns=3,
                inner_compact=existing_compactor.compact,
            )
        )
    """
    state = {"call_count": 0}

    async def cb(messages):
        state["call_count"] += 1
        # 周期性 save
        if state["call_count"] % save_every_n_turns == 0:
            try:
                snap = Snapshot(
                    task_id=task_id,
                    runtime_id=runtime_id,
                    session_id=session_id,
                    turn=state["call_count"],
                    tool_calls_made=0,  # AgentLoop 没暴露这个数to callback；可后续增强
                    messages=list(messages),
                )
                checkpoint_store.save(snap)
            except Exception as e:
                logger.warning(f"[Checkpoint] 自动快照failed: {e}")

        # 如有内层 compactor，调它
        if inner_compact is not None:
            return await inner_compact(messages)
        return messages

    return cb
