"""SQLite WAL 在线备份脚本单元测试。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.backup_sqlite import backup_sqlite


class BackupSqliteTests(unittest.TestCase):
    def test_online_backup_preserves_wal_transactions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "boxpilot.db"
            dst = tmp_path / "snap" / "boxpilot.db"

            # 保持写连接打开并处于 WAL 模式，确保未 checkpoint 的记录也能通过在线备份 API 完整导出
            conn = sqlite3.connect(str(src))
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
                conn.execute("INSERT INTO items (name) VALUES ('from-wal')")
                conn.commit()

                info = backup_sqlite(src, dst)
                self.assertEqual(info["integrity"], "ok")
                self.assertTrue(dst.is_file())
            finally:
                conn.close()

            verify = sqlite3.connect(str(dst))
            try:
                rows = verify.execute("SELECT name FROM items").fetchall()
                self.assertEqual(rows, [("from-wal",)])
            finally:
                verify.close()


if __name__ == "__main__":
    unittest.main()
