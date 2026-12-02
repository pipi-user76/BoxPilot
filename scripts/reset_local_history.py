"""文件职责：在线备份后清空本地业务历史，保留账号、数据库结构与版本。"""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import shutil
import sqlite3


HISTORY_TABLES = {
    'work_drafts', 'tasks', 'steps', 'artifacts', 'schedules', 'notifications', 'apscheduler_jobs',
    'knowledge_bases', 'kb_documents', 'kb_messages', 'task_messages', 'kb_chunks',
    'kb_conversations', 'tags', 'task_tags', 'kb_document_tags', 'annotations',
    'workspaces', 'workspace_resources', 'resource_revisions', 'agent_runs',
    'agent_events', 'agent_artifacts', 'agent_deliveries', 'agent_run_requests',
    'workspace_wiki_revisions', 'knowledge_topics', 'knowledge_topic_revisions',
    'knowledge_wiki_proposals', 'workspace_knowledge_bindings', 'knowledge_archive_proposals',
    'checkpoints', 'writes', 'checkpoint_writes', 'checkpoint_blobs',
}


def reset_history(database: Path, backup_root: Path, chroma_path: Path | None = None) -> dict:
    """调用前停止使用该数据库的服务；不删除任何产物文件或账号。"""
    database = database.resolve()
    if not database.is_file():
        raise ValueError('目标数据库不存在')
    backup_root.mkdir(parents=True, exist_ok=False)
    with closing(sqlite3.connect(database)) as db:
        tables = {row[0]: row[1] or '' for row in db.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        unknown = set(tables) - HISTORY_TABLES - {'users', 'kb_chunks_fts', 'checkpoint_migrations'} - {name for name in tables if name.startswith('kb_chunks_fts_')}
        if unknown:
            raise ValueError('发现未识别表，停止清理：' + ', '.join(sorted(unknown)))
        with closing(sqlite3.connect(backup_root / 'boxpilot.db')) as backup:
            db.backup(backup)
            if backup.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RuntimeError('备份完整性检查失败，未清理历史')
        before = {name: db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in sorted(HISTORY_TABLES.intersection(tables))}
        users = db.execute('SELECT COUNT(*) FROM users').fetchone()[0] if 'users' in tables else 0
        if chroma_path is not None and chroma_path.is_dir():
            shutil.copytree(chroma_path, backup_root / 'chroma')
            import chromadb
            client = chromadb.PersistentClient(path=str(chroma_path))
            if any(getattr(c, 'name', c) == 'kb_chunks' for c in client.list_collections()):
                client.delete_collection('kb_chunks')
        db.execute('PRAGMA foreign_keys=ON')
        with db:
            for name in sorted(HISTORY_TABLES.intersection(tables)):
                db.execute(f'DELETE FROM "{name}"')
            if 'kb_chunks_fts' in tables:
                # External-content FTS is maintained by kb_chunks delete triggers.
                # Clearing FTS first would make those trigger deletes inconsistent.
                if "content='kb_chunks'" in tables['kb_chunks_fts'].replace(' ', ''):
                    db.execute("INSERT INTO kb_chunks_fts(kb_chunks_fts) VALUES ('rebuild')")
                else:
                    db.execute('DELETE FROM kb_chunks_fts')
            if db.execute('PRAGMA foreign_key_check').fetchone():
                raise RuntimeError('外键检查失败，业务表清理已回滚')
        after = {name: db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in before}
        if any(after.values()):
            raise RuntimeError('部分历史记录未清空')
        report = {'backup': str(backup_root), 'before': before, 'after': after, 'users_preserved': users, 'integrity': db.execute('PRAGMA quick_check').fetchone()[0]}
        (backup_root / 'reset-summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        return report


def main() -> None:
    from backend.config import settings
    parser = argparse.ArgumentParser(description='停止服务后，备份并清空业务历史，保留账号。')
    parser.add_argument('--execute', action='store_true', required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    database = settings.DATABASE_PATH.resolve()
    chroma = settings.CHROMA_PATH.resolve()
    if not database.is_relative_to(root) or not chroma.is_relative_to(root):
        raise ValueError('只允许清理当前项目目录内的数据库与向量索引')
    backup = root / 'runtime' / 'backups' / ('history-reset-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    if args.execute:
        print(json.dumps(reset_history(database, backup, chroma), ensure_ascii=False))


if __name__ == '__main__':
    main()
