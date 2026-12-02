"""文件职责：LangGraph 状态图与 SQLite WAL Checkpointer 公共管理模块。"""

from __future__ import annotations

from pathlib import Path
import sqlite3
import threading
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver


class SharedSqliteCheckpointer:
    """复用 BoxPilot 现有 SQLite WAL 数据库的线程安全 LangGraph Checkpointer。"""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._saver: SqliteSaver | None = None

    def get_saver(self) -> SqliteSaver:
        with self._lock:
            if self._saver is None:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA busy_timeout=5000")
                saver = SqliteSaver(conn)
                saver.setup()
                self._conn = conn
                self._saver = saver
            return self._saver

    def get_checkpoint_state(self, thread_id: str) -> dict[str, Any] | None:
        saver = self.get_saver()
        tup = saver.get_tuple({"configurable": {"thread_id": thread_id}})
        if tup is None:
            return None
        return {
            "thread_id": thread_id,
            "checkpoint_id": tup.checkpoint.get("id"),
            "ts": tup.checkpoint.get("ts"),
            "channel_values": tup.checkpoint.get("channel_values") or {},
        }

    def delete_thread(self, thread_id: str) -> None:
        with self._lock:
            conn = self._conn
            owns_conn = False
            if conn is None:
                if not self.db_path.is_file():
                    return
                conn = sqlite3.connect(str(self.db_path), timeout=5)
                owns_conn = True
            try:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('checkpoints', 'writes')"
                    ).fetchall()
                }
                if "checkpoints" in tables:
                    conn.execute("DELETE FROM checkpoints WHERE thread_id = ?", (thread_id,))
                if "writes" in tables:
                    conn.execute("DELETE FROM writes WHERE thread_id = ?", (thread_id,))
                conn.commit()
            finally:
                if owns_conn:
                    conn.close()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None
                    self._saver = None
