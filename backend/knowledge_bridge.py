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
            db.execute('CREATE TABLE IF NOT EXISTS user_default_kbs (owner_id TEXT NOT NULL, kb_id TEXT NOT NULL, PRIMARY KEY(owner_id,kb_id))')
            db.execute("CREATE TABLE IF NOT EXISTS workspace_kb_settings (workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE, auto_archive_pinned INTEGER NOT NULL DEFAULT 0, auto_archive_kb_id TEXT NOT NULL DEFAULT '')")

    def topics(self, kb_id: str, owner_id: str) -> list[dict[str, Any]]:
        self.kb.require(kb_id, owner_id)
        with self.store._connection() as db:
            rows = db.execute('SELECT r.payload_json FROM knowledge_topics t JOIN knowledge_topic_revisions r ON r.kb_id=t.kb_id AND r.slug=t.slug AND r.revision=t.revision WHERE t.kb_id=?', (kb_id,)).fetchall()
        kb_docs = self.kb.list_documents(kb_id, owner_id)
        doc_map = {d.id: d for d in kb_docs}
        result = []
        for row in rows:
            topic = json.loads(row[0])
            stale = []
            source_ids: set[str] = set()
            for source in topic['sources']:
                sid = source['document_id']
                source_ids.add(sid)
                doc = doc_map.get(sid) or self.kb.store.get_kb_document(sid)
                if doc is None or doc.kb_id != kb_id or hashlib.sha256(doc.content.encode('utf-8')).hexdigest() != source['revision']:
                    stale.append(sid)
            new_sources = [
                {'document_id': d.id, 'title': d.title}
                for d in kb_docs
                if d.id not in source_ids
            ]
            result.append({
                **topic,
                'stale': bool(stale),
                'changed_sources': stale,
                'new_sources': new_sources,
                'needs_update': bool(stale or new_sources),
            })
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
        deduped = list(dict.fromkeys(ids))
        for kb_id in deduped:
            self.kb.require(kb_id, owner_id)
        with self.store._connection(write=True) as db:
            db.execute('DELETE FROM workspace_knowledge_bindings WHERE workspace_id=?', (workspace_id,))
            db.executemany('INSERT INTO workspace_knowledge_bindings VALUES (?,?)', [(workspace_id, k) for k in deduped])
        return deduped

    def default_kbs(self, owner_id: str) -> list[str]:
        with self.store._connection() as db:
            ids = {r[0] for r in db.execute('SELECT kb_id FROM user_default_kbs WHERE owner_id=?', (owner_id,)).fetchall()}
        return [k.id for k in self.kb.list(owner_id) if k.id in ids]

    def set_default_kbs(self, owner_id: str, ids: list[str]) -> list[str]:
        deduped = list(dict.fromkeys(ids))
        for kb_id in deduped:
            self.kb.require(kb_id, owner_id)
        with self.store._connection(write=True) as db:
            db.execute('DELETE FROM user_default_kbs WHERE owner_id=?', (owner_id,))
            db.executemany('INSERT INTO user_default_kbs VALUES (?,?)', [(owner_id, k) for k in deduped])
        return deduped

    def apply_defaults_to_workspace(self, workspace_id: str, owner_id: str) -> list[str]:
        defaults = self.default_kbs(owner_id)
        if not defaults:
            return []
        return self.bind(workspace_id, owner_id, defaults)

    def binding_settings(self, workspace_id: str, owner_id: str) -> dict[str, Any]:
        kb_ids = self.bindings(workspace_id, owner_id)
        with self.store._connection() as db:
            row = db.execute(
                'SELECT auto_archive_pinned, auto_archive_kb_id FROM workspace_kb_settings WHERE workspace_id=?',
                (workspace_id,),
            ).fetchone()
        auto_enabled = bool(row['auto_archive_pinned']) if row else False
        target_kb_id = str(row['auto_archive_kb_id'] or '') if row else ''
        owned_kbs = {k.id: k for k in self.kb.list(owner_id)}
        if target_kb_id and target_kb_id not in owned_kbs:
            target_kb_id = ''
        if not target_kb_id and kb_ids:
            target_kb_id = kb_ids[0]
        bound_summaries = []
        for kid in kb_ids:
            kb_rec = owned_kbs.get(kid)
            if kb_rec is None:
                continue
            try:
                stale_cnt = sum(1 for t in self.topics(kid, owner_id) if t.get('needs_update'))
            except Exception:  # noqa: BLE001
                stale_cnt = 0
            bound_summaries.append({
                'id': kb_rec.id,
                'name': kb_rec.name,
                'stale_topic_count': stale_cnt,
            })
        return {
            'kb_ids': kb_ids,
            'auto_archive_pinned': auto_enabled,
            'auto_archive_kb_id': target_kb_id,
            'bound_kb_summaries': bound_summaries,
        }

    def update_binding_settings(
        self,
        workspace_id: str,
        owner_id: str,
        *,
        kb_ids: list[str] | None = None,
        auto_archive_pinned: bool | None = None,
        auto_archive_kb_id: str | None = None,
    ) -> dict[str, Any]:
        self.workspace.require_workspace(workspace_id, owner_id)
        if kb_ids is not None:
            self.bind(workspace_id, owner_id, kb_ids)
        if auto_archive_pinned is not None or auto_archive_kb_id is not None:
            current = self.binding_settings(workspace_id, owner_id)
            next_enabled = current['auto_archive_pinned'] if auto_archive_pinned is None else bool(auto_archive_pinned)
            next_kb = current['auto_archive_kb_id'] if auto_archive_kb_id is None else (auto_archive_kb_id or '').strip()
            if next_kb:
                self.kb.require(next_kb, owner_id)
            with self.store._connection(write=True) as db:
                db.execute(
                    'INSERT OR REPLACE INTO workspace_kb_settings (workspace_id, auto_archive_pinned, auto_archive_kb_id) VALUES (?,?,?)',
                    (workspace_id, 1 if next_enabled else 0, next_kb),
                )
        return self.binding_settings(workspace_id, owner_id)

    def auto_archive_if_enabled(self, workspace_id: str, owner_id: str, artifact_id: str) -> dict[str, Any] | None:
        """若当前工作空间开启了“置顶定稿自动归档”，则幂等归档到目标知识库。"""
        cfg = self.binding_settings(workspace_id, owner_id)
        if not cfg['auto_archive_pinned']:
            return None
        target_kb_id = cfg['auto_archive_kb_id'] or (cfg['kb_ids'][0] if cfg['kb_ids'] else '')
        if not target_kb_id:
            return {'archived': False, 'message': '已开启置顶自动归档，但尚未绑定目标知识库。'}
        try:
            kb = self.kb.require(target_kb_id, owner_id)
            proposal = self.propose(workspace_id, owner_id, target_kb_id, artifact_id)
            if proposal.get('status') == 'committed':
                return {'archived': True, 'already': True, 'kb_id': kb.id, 'kb_name': kb.name, 'document_id': proposal.get('document_id')}
            committed = self.commit(proposal['id'], owner_id)
            return {'archived': True, 'already': False, 'kb_id': kb.id, 'kb_name': kb.name, 'document_id': committed.get('document_id')}
        except WorkspaceError as exc:
            return {'archived': False, 'message': exc.message}

    @staticmethod
    def _extract_query_terms(query: str) -> list[str]:
        cleaned = (query or '').strip().lower()
        if len(cleaned) < 2:
            return []
        terms: list[str] = []
        # 英文/数字词元
        for tok in re.findall(r'[a-z0-9_.-]{2,}', cleaned):
            if tok not in terms:
                terms.append(tok)
        # 中文片段与 2-gram
        for seg in re.findall(r'[\u4e00-\u9fff]{2,}', cleaned):
            if seg not in terms:
                terms.append(seg)
            if len(seg) > 2:
                for i in range(0, min(len(seg) - 1, 14)):
                    bg = seg[i:i + 2]
                    if bg not in terms:
                        terms.append(bg)
        return terms[:24]

    def recommend_kbs(self, owner_id: str, query: str, *, limit: int = 3) -> list[dict[str, Any]]:
        """零模型开销的知识库意图推荐：基于知识库名、备注、专题 Wiki 与文档标题/正文匹配。"""
        terms = self._extract_query_terms(query)
        if not terms:
            return []
        kbs = self.kb.list(owner_id)
        if not kbs:
            return []
        scored: list[dict[str, Any]] = []
        for kb in kbs:
            score = 0
            reason = ''
            name_low = (kb.name or '').lower()
            note_low = (kb.note or '').lower()
            name_hits = sum(1 for t in terms if t in name_low)
            if name_hits:
                score += name_hits * 6
                reason = f'命中知识库名称「{kb.name}」'
            note_hits = sum(1 for t in terms if t in note_low)
            if note_hits:
                score += note_hits * 3
                reason = reason or '命中知识库说明'
            try:
                topics = self.topics(kb.id, owner_id)
            except Exception:  # noqa: BLE001
                topics = []
            for topic in topics:
                slug_low = str(topic.get('slug') or '').lower()
                content_low = str(topic.get('content') or '')[:1200].lower()
                th = sum(1 for t in terms if t in slug_low or t in content_low)
                if th:
                    score += th * 4
                    if not reason:
                        reason = f"命中专题 Wiki「{topic.get('slug')}」"
            docs = self.kb.list_documents(kb.id, owner_id)
            best_doc_title = ''
            best_doc_hits = 0
            for doc in docs[:40]:
                title_low = (doc.title or '').lower()
                snippet_low = (doc.content or '')[:1500].lower()
                dh = sum(2 for t in terms if t in title_low) + sum(1 for t in terms if t in snippet_low)
                if dh > 0:
                    score += min(dh, 8)
                    if dh > best_doc_hits:
                        best_doc_hits = dh
                        best_doc_title = doc.title
            if best_doc_title and not reason:
                reason = f'命中文档《{best_doc_title[:24]}》'
            if score > 0:
                scored.append({
                    'id': kb.id,
                    'name': kb.name,
                    'note': kb.note,
                    'score': score,
                    'reason': reason or '内容相关',
                })
        scored.sort(key=lambda item: (-item['score'], item['name']))
        return scored[:max(1, min(limit, 10))]

    def render_bound_topics_prompt(self, workspace_id: str, owner_id: str, *, max_chars: int = 2400) -> str:
        """渲染当前工作空间已绑定知识库的专题 Wiki 总纲，供 Agent 作为先导地图优先参考。"""
        bound_ids = self.bindings(workspace_id, owner_id)
        if not bound_ids:
            return ''
        kb_map = {k.id: k for k in self.kb.list(owner_id)}
        parts: list[str] = []
        used = 0
        for kb_id in bound_ids:
            kb = kb_map.get(kb_id)
            if kb is None:
                continue
            try:
                topics = self.topics(kb_id, owner_id)
            except Exception:  # noqa: BLE001
                continue
            for topic in topics[:4]:
                content = str(topic.get('content') or '').strip()
                if not content:
                    continue
                budget = min(900, max_chars - used)
                if budget <= 120:
                    break
                status_tag = '待复核更新' if topic.get('needs_update') else '已审核'
                chunk = content[:budget] + ('...' if len(content) > budget else '')
                parts.append(f"### 知识库「{kb.name}」/ 专题 `{topic.get('slug')}`（{status_tag}）\n{chunk}")
                used += len(chunk)
            if max_chars - used <= 120:
                break
        return '\n\n'.join(parts)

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
            try:
                affected_topics = [t['slug'] for t in self.topics(p['kb_id'], owner_id) if t.get('needs_update')]
            except Exception:  # noqa: BLE001
                affected_topics = []
            return {**p, 'status': 'committed', 'document_id': doc.id, 'affected_topics': affected_topics}

    def list_archive_proposals(self, workspace_id: str, owner_id: str) -> list[dict[str, Any]]:
        """查询当前工作空间的产物归档状态，供工作台成果卡片展示已归档徽标。"""
        self.workspace.require_workspace(workspace_id, owner_id)
        kb_map = {k.id: k.name for k in self.kb.list(owner_id)}
        with self.store._connection() as db:
            rows = db.execute(
                "SELECT id, workspace_id, kb_id, artifact_id, sha256, status, document_id "
                "FROM knowledge_archive_proposals WHERE workspace_id=? AND owner_id=?",
                (workspace_id, owner_id),
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            if item['kb_id'] not in kb_map:
                continue
            item['kb_name'] = kb_map[item['kb_id']]
            result.append(item)
        return result

    def linked_workspaces(self, kb_id: str, owner_id: str) -> dict[str, Any]:
        """反向查询绑定了该知识库的工作台会话，以及由工作台沉淀入库文档的溯源映射。"""
        self.kb.require(kb_id, owner_id)
        all_ws = {w.id: w for w in self.workspace.store.list_workspaces(owner_id)}
        with self.store._connection() as db:
            bound_rows = db.execute(
                "SELECT workspace_id FROM workspace_knowledge_bindings WHERE kb_id=?",
                (kb_id,),
            ).fetchall()
            archive_rows = db.execute(
                "SELECT id, workspace_id, artifact_id, document_id, status "
                "FROM knowledge_archive_proposals WHERE kb_id=? AND owner_id=? AND status='committed' AND document_id IS NOT NULL",
                (kb_id, owner_id),
            ).fetchall()
        workspaces = []
        for r in bound_rows:
            ws = all_ws.get(r['workspace_id'])
            if ws is not None:
                workspaces.append({
                    'id': ws.id,
                    'name': ws.name,
                    'updated_at': ws.updated_at.isoformat() if hasattr(ws.updated_at, 'isoformat') else str(ws.updated_at),
                })
        workspaces.sort(key=lambda x: x['updated_at'], reverse=True)

        archived_sources: dict[str, dict[str, Any]] = {}
        for r in archive_rows:
            ws = all_ws.get(r['workspace_id'])
            archived_sources[str(r['document_id'])] = {
                'proposal_id': r['id'],
                'workspace_id': r['workspace_id'],
                'workspace_name': ws.name if ws is not None else '已删除会话',
                'workspace_exists': ws is not None,
                'artifact_id': r['artifact_id'],
            }
        return {
            'kb_id': kb_id,
            'workspaces': workspaces,
            'archived_sources': archived_sources,
        }

    def open_workspace_for_kb(self, kb_id: str, owner_id: str, name: str | None = None):
        """一键从知识库拉起一个已自动绑定该知识库的工作台会话。"""
        kb = self.kb.require(kb_id, owner_id)
        base_name = (name or f'【知识库】{kb.name}').strip() or f'【知识库】{kb.name}'
        unique_name = self.workspace.store.ensure_unique_workspace_name(owner_id, base_name)
        created = self.workspace.create_workspace(
            owner_id, unique_name, f'基于知识库「{kb.name}」发起的工作台会话'
        )
        merged_kbs = list(dict.fromkeys([kb.id, *self.default_kbs(owner_id)]))
        self.update_binding_settings(
            created.id,
            owner_id,
            kb_ids=merged_kbs,
            auto_archive_kb_id=kb.id,
        )
        return created
