import { useState } from 'react';
import { apiRequest } from '../../api/client';
import { MarkdownContent } from '../../components/MarkdownContent';

interface Topic { slug: string; revision: string; content: string; stale?: boolean; updated_at?: string }
interface Proposal { id: string; base_revision: string; content: string; previous_content: string }

export function KnowledgeTopics({ kbId, documentIds }: { kbId: string; documentIds: string[] }) {
  const [topics, setTopics] = useState<Topic[]>([]);
  const [slug, setSlug] = useState('overview');
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [draft, setDraft] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  async function perform(action: () => Promise<void>) {
    setBusy(true); setNotice('');
    try { await action(); } catch (e) { setNotice(e instanceof Error ? e.message : '专题操作失败'); } finally { setBusy(false); }
  }
  async function refresh() { setTopics(await apiRequest<Topic[]>(`/kb/${kbId}/topics`)); }
  return <details className="bp-kb-topic-panel" style={{ margin: '8px 16px', padding: 12, border: '1px solid #c7dada', borderRadius: 10 }} onToggle={e => { if (e.currentTarget.open) void perform(refresh); }}><summary>长期专题 Wiki · 审核、版本与过时检查</summary>
    <p>从当前已保存的文档范围生成资料整理草稿；审核内容与来源后发布，不自动替代旧结论。</p>
    <label>专题标识 <input aria-label="专题标识" value={slug} onChange={e => setSlug(e.target.value)} disabled={busy || !!proposal} /></label>{' '}
    <button type="button" disabled={busy || !documentIds.length || !!proposal} onClick={() => void perform(async () => {
      const next = await apiRequest<Proposal>(`/kb/${kbId}/wiki-proposals`, { method: 'POST', body: { slug, document_ids: documentIds } }); setProposal(next); setDraft(next.content);
    })}>准备更新提案</button>
    {!proposal && <details><summary>手动编写或重建专题</summary><p>移除已失效的旧结论，并使用当前选定文档作为新版本来源。</p><textarea aria-label="手动专题内容" style={{ width: '100%', minHeight: 120 }} value={draft} onChange={e => setDraft(e.target.value)} /><button disabled={busy || !draft.trim() || !documentIds.length} onClick={() => void perform(async () => { const next = await apiRequest<Proposal>(`/kb/${kbId}/wiki-proposals`, { method: 'POST', body: { slug, document_ids: documentIds, content: draft } }); setProposal(next); })}>提交为审核草稿</button></details>}
    {proposal && <section><h3>审核专题更新</h3><details><summary>原版本</summary><MarkdownContent content={proposal.previous_content || '尚无原版本'} /></details><label>更新草稿<textarea aria-label="专题更新草稿" style={{ width: '100%', minHeight: 180 }} value={draft} onChange={e => setDraft(e.target.value)} /></label><details><summary>预览更新</summary><MarkdownContent content={draft} /></details><p>请核对新旧资料的分歧、适用范围和引用，审核不等于所有结论已经独立验证。</p><button disabled={busy} onClick={() => setProposal(null)}>取消提案</button>{' '}<button disabled={busy || !draft.trim()} onClick={() => void perform(async () => { await apiRequest(`/wiki-proposals/${proposal.id}/apply`, { method: 'POST', body: { content: draft, expected_revision: proposal.base_revision } }); setProposal(null); await refresh(); setNotice('已发布新版本，历史继续保留。'); })}>审核并发布</button></section>}
    {topics.map(topic => <details key={topic.slug}><summary>{topic.slug} · {topic.stale ? '来源变化，待复核' : '已审核版本'}</summary><MarkdownContent content={topic.content} /><button disabled={busy} onClick={() => void perform(async () => {
      const history = await apiRequest<Topic[]>(`/kb/${kbId}/topics/${encodeURIComponent(topic.slug)}/revisions`);
      const prior = history.find(r => r.revision !== topic.revision);
      if (!prior) { setNotice('尚无更早版本'); return; }
      const next = await apiRequest<Proposal>(`/kb/${kbId}/wiki-proposals`, { method: 'POST', body: { slug: topic.slug, document_ids: documentIds, content: prior.content } }); setSlug(topic.slug); setProposal(next); setDraft(next.content);
    })}>恢复上一版到审核草稿</button></details>)}{notice && <p role="status">{notice}</p>}
  </details>;
}
