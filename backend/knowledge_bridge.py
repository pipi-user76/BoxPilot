"""文件职责：持久化显式知识绑定、归档提案和独立知识副本，复用现有知识库。"""

from __future__ import annotations

import hashlib
import json
import threading
import re
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from backend.workspace.store import WorkspaceError

_archive_lock = threading.RLock()


class KnowledgeBridge:
    def __init__(self, workspace, kb):
        self.workspace = workspace
        self.kb = kb
        self.store = workspace.store
        with self.store._connection(write=True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS knowledge_topics (kb_id TEXT NOT NULL, slug TEXT NOT NULL, revision TEXT NOT NULL, PRIMARY KEY(kb_id,slug))')
            db.execute('CREATE TABLE IF NOT EXISTS knowledge_topic_revisions (kb_id TEXT NOT NULL, slug TEXT NOT NULL, revision TEXT NOT NULL, payload_json TEXT NOT NULL, PRIMARY KEY(kb_id,slug,revision))')
            db.execute('CREATE TABLE IF NOT EXISTS knowledge_wiki_proposals (id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, kb_id TEXT NOT NULL, slug TEXT NOT NULL, base_revision TEXT NOT NULL, payload_json TEXT NOT NULL, applied_revision TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS workspace_knowledge_bindings (workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE, kb_id TEXT NOT NULL, PRIMARY KEY(workspace_id,kb_id))')
            db.execute('CREATE TABLE IF NOT EXISTS knowledge_archive_proposals (id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, workspace_id TEXT NOT NULL, kb_id TEXT NOT NULL, artifact_id TEXT NOT NULL, sha256 TEXT NOT NULL, status TEXT NOT NULL, document_id TEXT, UNIQUE(workspace_id,kb_id,artifact_id))')

    def topics(self, kb_id: str, owner_id: str) -> list[dict[str, Any]]:
        self.kb.require(kb_id, owner_id)
        with self.store._connection() as db:
            rows = db.execute('SELECT r.payload_json FROM knowledge_topics t JOIN knowledge_topic_revisions r ON r.kb_id=t.kb_id AND r.slug=t.slug AND r.revision=t.revision WHERE t.kb_id=?', (kb_id,)).fetchall()
        result = []
        for row in rows:
            topic = json.loads(row[0])
            stale = []
            for source in topic['sources']:
                doc = self.kb.store.get_kb_document(source['document_id'])
                if doc is None or doc.kb_id != kb_id or hashlib.sha256(doc.content.encode('utf-8')).hexdigest() != source['revision']:
                    stale.append(source['document_id'])
            result.append({**topic, 'stale': bool(stale), 'changed_sources': stale})
        return result

    def propose_topic(self, kb_id: str, owner_id: str, slug: str, document_ids: list[str], content: str | None = None) -> dict[str, Any]:
        self.kb.require(kb_id, owner_id)
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,60}', slug):
            raise WorkspaceError('INVALID_TOPIC_SLUG', '专题标识仅支持字母、数字、下划线和连字符', 422)
        documents = {d.id: d for d in self.kb.list_documents(kb_id, owner_id)}
        if not document_ids or any(d not in documents for d in document_ids):
            raise WorkspaceError('TOPIC_SOURCES_INVALID', '请选择本知识库内的有效来源文档', 422)
        current = next((t for t in self.topics(kb_id, owner_id) if t['slug'] == slug), None)
        sources = [{'document_id': d, 'title': documents[d].title, 'revision': hashlib.sha256(documents[d].content.encode('utf-8')).hexdigest()} for d in dict.fromkeys(document_ids)]
        if content is None:
            if current:
                sources = list({item['document_id']: item for item in current['sources'] + sources}.values())
            if any(source['document_id'] not in documents for source in sources):
                raise WorkspaceError('TOPIC_SOURCE_REMOVED', '原专题来源已删除，请手动重建内容并选择当前有效来源。', 409)
            base = current['content'] if current else f'# {slug}\n\n## 专题概览\n\n待审核整理。'
            content = base + '\n\n## 本次新增资料与待复核事项\n\n' + '\n\n'.join(f"### {documents[s['document_id']].title}\n\n> 以下为来源节选，不代表已验证结论。\n\n{documents[s['document_id']].content[:1500]}\n\n来源文档：{s['document_id']}；修订：{s['revision']}" for s in sources) + '\n\n## 信息缺口\n\n请核对新旧资料是否冲突、结论适用条件及需要进一步验证的问题。'
        if len(content) > 40_000 or not content.strip():
            raise WorkspaceError('TOPIC_CONTENT_INVALID', '专题内容应为 1–40000 字符', 422)
        proposal = {'id': 'wp_' + uuid4().hex, 'kb_id': kb_id, 'slug': slug, 'base_revision': current['revision'] if current else '', 'previous_content': current['content'] if current else '', 'content': content, 'sources': sources, 'review_status': 'pending'}
        with self.store._connection(write=True) as db:
            db.execute('INSERT INTO knowledge_wiki_proposals VALUES (?,?,?,?,?,?,NULL)', (proposal['id'], owner_id, kb_id, slug, proposal['base_revision'], json.dumps(proposal, ensure_ascii=False)))
        return proposal

    def apply_topic(self, proposal_id: str, owner_id: str, content: str, expected_revision: str) -> dict[str, Any]:
        if not content.strip() or len(content) > 40_000:
            raise WorkspaceError('TOPIC_CONTENT_INVALID', '专题内容应为 1–40000 字符', 422)
        with _archive_lock:
            with self.store._connection() as db:
                row = db.execute('SELECT * FROM knowledge_wiki_proposals WHERE id=? AND owner_id=?', (proposal_id, owner_id)).fetchone()
            if row is None:
                raise WorkspaceError('WIKI_PROPOSAL_NOT_FOUND', '更新提案不存在', 404)
            p = json.loads(row['payload_json'])
            self.kb.require(p['kb_id'], owner_id)
            if row['applied_revision']:
                return {'revision': row['applied_revision'], 'status': 'applied'}
            for source in p['sources']:
                doc = self.kb.store.get_kb_document(source['document_id'])
                if doc is None or doc.kb_id != p['kb_id'] or hashlib.sha256(doc.content.encode('utf-8')).hexdigest() != source['revision']:
                    raise WorkspaceError('TOPIC_SOURCE_CHANGED', '来源已变化，请重新生成并审核提案', 409)
            revision = uuid4().hex
            payload = {**p, 'content': content, 'revision': revision, 'review_status': 'reviewed', 'reviewed_by': owner_id, 'updated_at': datetime.now(timezone.utc).isoformat()}
            with self.store._connection(write=True) as db:
                current = db.execute('SELECT revision FROM knowledge_topics WHERE kb_id=? AND slug=?', (p['kb_id'], p['slug'])).fetchone()
                if expected_revision != p['base_revision'] or (current[0] if current else '') != expected_revision:
                    raise WorkspaceError('WIKI_REVISION_CONFLICT', '专题已更新，请重新审核差异', 409)
                db.execute('INSERT INTO knowledge_topic_revisions VALUES (?,?,?,?)', (p['kb_id'], p['slug'], revision, json.dumps(payload, ensure_ascii=False)))
                db.execute('INSERT OR REPLACE INTO knowledge_topics VALUES (?,?,?)', (p['kb_id'], p['slug'], revision))
                db.execute('UPDATE knowledge_wiki_proposals SET applied_revision=? WHERE id=?', (revision, proposal_id))
            return {'revision': revision, 'status': 'applied'}

    def topic_history(self, kb_id: str, owner_id: str, slug: str) -> list[dict[str, Any]]:
        self.kb.require(kb_id, owner_id)
        with self.store._connection() as db:
            rows = db.execute('SELECT payload_json FROM knowledge_topic_revisions WHERE kb_id=? AND slug=?', (kb_id, slug)).fetchall()
        return sorted((json.loads(r[0]) for r in rows), key=lambda p: p['updated_at'], reverse=True)

    def bindings(self, workspace_id: str, owner_id: str) -> list[str]:
        self.workspace.require_workspace(workspace_id, owner_id)
        with self.store._connection() as db:
            ids = [r[0] for r in db.execute('SELECT kb_id FROM workspace_knowledge_bindings WHERE workspace_id=?', (workspace_id,)).fetchall()]
        # A deleted or revoked KB no longer grants access, even if its binding remains.
        return [k.id for k in self.kb.list(owner_id) if k.id in ids]

    def bind(self, workspace_id: str, owner_id: str, ids: list[str]) -> list[str]:
        self.workspace.require_workspace(workspace_id, owner_id)
        for kb_id in ids:
            self.kb.require(kb_id, owner_id)
        with self.store._connection(write=True) as db:
            db.execute('DELETE FROM workspace_knowledge_bindings WHERE workspace_id=?', (workspace_id,))
            db.executemany('INSERT INTO workspace_knowledge_bindings VALUES (?,?)', [(workspace_id, k) for k in dict.fromkeys(ids)])
        return ids

    def propose(self, workspace_id: str, owner_id: str, kb_id: str, artifact_id: str) -> dict[str, Any]:
        self.kb.require(kb_id, owner_id)
        art, path = self.workspace.resolve_artifact_path(workspace_id, owner_id, artifact_id)
        if art.kind not in ('markdown', 'csv'):
            raise WorkspaceError('ARCHIVE_TYPE_UNSUPPORTED', '当前归档支持 Markdown 报告与 CSV 结果；原始证据请另行选择导入。', 422)
        if path.stat().st_size > 200_000:
            raise WorkspaceError('ARCHIVE_TOO_LARGE', '归档内容超过 200 KB，请选择精简报告。', 413)
        with self.store._connection(write=True) as db:
            db.execute('INSERT OR IGNORE INTO knowledge_archive_proposals VALUES (?,?,?,?,?,?,?,NULL)', (f'ap_{uuid4().hex}', owner_id, workspace_id, kb_id, artifact_id, art.sha256, 'pending'))
            row = db.execute('SELECT * FROM knowledge_archive_proposals WHERE workspace_id=? AND kb_id=? AND artifact_id=?', (workspace_id, kb_id, artifact_id)).fetchone()
        return dict(row)

    def commit(self, proposal_id: str, owner_id: str) -> dict[str, Any]:
        # Single-worker deployment; serialize threadpool requests and recover by stable source URL.
        with _archive_lock:
            with self.store._connection() as db:
                row = db.execute('SELECT * FROM knowledge_archive_proposals WHERE id=? AND owner_id=?', (proposal_id, owner_id)).fetchone()
            if row is None:
                raise WorkspaceError('ARCHIVE_NOT_FOUND', '归档提案不存在', 404)
            p = dict(row)
            self.kb.require(p['kb_id'], owner_id)
            if p['status'] == 'committed':
                doc = self.kb.store.get_kb_document(p['document_id'])
                if doc is None or doc.kb_id != p['kb_id']:
                    raise WorkspaceError('ARCHIVED_DOCUMENT_REMOVED', '归档文档已被删除，不会静默重新创建。', 409)
                return p
            art, path = self.workspace.resolve_artifact_path(p['workspace_id'], owner_id, p['artifact_id'])
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != p['sha256']:
                raise WorkspaceError('ARTIFACT_CHANGED', '成果内容已变化，请重新创建提案。', 409)
            source = f"boxpilot:archive:{proposal_id}"
            doc = next((d for d in self.kb.list_documents(p['kb_id'], owner_id) if d.url == source), None)
            if doc is None:
                provenance = json.dumps({'workspace_id': p['workspace_id'], 'run_id': art.run_id, 'artifact_id': art.id, 'sha256': art.sha256}, ensure_ascii=False)
                # The document owns its content; deletion of the workspace cannot remove it.
                doc = self.kb.add_text(p['kb_id'], owner_id, title=art.filename, url=source, content=data.decode('utf-8') + '\n\n---\n来源快照：' + provenance)
            with self.store._connection(write=True) as db:
                db.execute("UPDATE knowledge_archive_proposals SET status='committed', document_id=? WHERE id=?", (doc.id, proposal_id))
            return {**p, 'status': 'committed', 'document_id': doc.id}
