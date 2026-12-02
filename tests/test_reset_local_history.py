"""文件职责：验证历史清理保留账号、备份与数据库结构。"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from backend.models import TaskType
from backend.sqlite_store import SQLiteTaskStore
from scripts.reset_local_history import reset_history


class ResetHistoryTests(unittest.TestCase):
    def test_backup_and_clear_history_keep_users_and_schema(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = SQLiteTaskStore(root / 'db.sqlite')
            store.init_db()
            store.create_task(TaskType.MOCK, {'history': True})
            with closing(sqlite3.connect(store.path)) as db:
                db.execute("INSERT INTO users VALUES ('u','user','password-hash',1,'2026-12-02',NULL)")
                db.execute("CREATE VIRTUAL TABLE kb_chunks_fts USING fts5(text,heading,content='kb_chunks',content_rowid='id')")
                db.execute("CREATE TRIGGER kb_chunks_ai AFTER INSERT ON kb_chunks BEGIN INSERT INTO kb_chunks_fts(rowid,text,heading) VALUES(new.id,new.text,new.heading); END")
                db.execute("CREATE TRIGGER kb_chunks_ad AFTER DELETE ON kb_chunks BEGIN INSERT INTO kb_chunks_fts(kb_chunks_fts,rowid,text,heading) VALUES('delete',old.id,old.text,old.heading); END")
                db.execute("INSERT INTO kb_chunks(kb_id,document_id,chunk_index,heading,text,created_at) VALUES('kb','doc',0,'heading','history content','2026-12-02')")
                db.commit()
            result = reset_history(store.path, root / 'backup')
            self.assertEqual(result['users_preserved'], 1)
            self.assertEqual(result['after']['tasks'], 0)
            self.assertEqual(result['integrity'], 'ok')
            store.init_db()
            with closing(sqlite3.connect(root / 'backup' / 'boxpilot.db')) as backup:
                self.assertEqual(backup.execute('SELECT COUNT(*) FROM tasks').fetchone()[0], 1)
            with closing(sqlite3.connect(store.path)) as db:
                self.assertEqual(db.execute('SELECT username FROM users').fetchone()[0], 'user')

    def test_unknown_table_stops_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = SQLiteTaskStore(root / 'db.sqlite')
            store.init_db()
            store.create_task(TaskType.MOCK, {})
            with closing(sqlite3.connect(store.path)) as db:
                db.execute('CREATE TABLE unknown_data (value TEXT)')
                db.commit()
            with self.assertRaises(ValueError):
                reset_history(store.path, root / 'backup')
            self.assertEqual(store.count_tasks()['total'], 1)
