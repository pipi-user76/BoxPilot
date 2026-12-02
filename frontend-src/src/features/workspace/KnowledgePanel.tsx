import { useEffect, useState } from 'react';
import { kbApi } from '../../api';
import { apiRequest } from '../../api/client';
import type { KnowledgeBaseRecord } from '../../types';

export function KnowledgePanel({ workspaceId, artifactId, initialKbId }: { workspaceId: string; artifactId?: string; initialKbId?: string }) {
  const [kbs, setKbs] = useState<KnowledgeBaseRecord[]>([]);
  const [bound, setBound] = useState<string[]>([]);
  const [target, setTarget] = useState('');
  const [proposal, setProposal] = useState<{ id: string; status: string } | null>(null);
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    void Promise.all([kbApi.list(), apiRequest<{ kb_ids: string[] }>(`/workspaces/${workspaceId}/knowledge-bindings`)]).then(([list, binding]) => {
      if (active) {
        setKbs(list); setBound(binding.kb_ids);
        if (!artifactId && initialKbId && list.some(k => k.id === initialKbId) && !binding.kb_ids.includes(initialKbId)) {
          void apiRequest<{ kb_ids: string[] }>(`/workspaces/${workspaceId}/knowledge-bindings`, { method: 'PUT', body: { kb_ids: [...binding.kb_ids, initialKbId] } }).then(result => { if (active) setBound(result.kb_ids); }).catch(() => { if (active) setNotice('绑定失败，请手动选择知识库'); });
        }
      }
    }).catch(() => { if (active) setNotice('知识库连接暂不可用'); });
    return () => { active = false; };
  }, [workspaceId, initialKbId, artifactId]);
  async function perform(action: () => Promise<void>) {
    setBusy(true); setNotice('');
    try { await action(); } catch (e) { setNotice(e instanceof Error ? e.message : '操作失败'); } finally { setBusy(false); }
  }
  return <details className="ws-steps-details"><summary>{artifactId ? '保存到知识库' : '引用知识库'}</summary>
    {!artifactId ? <><p>仅检索明确绑定的知识库；绑定可随时撤销。</p>{kbs.map(k => <label key={k.id} style={{ display: 'block' }}><input type="checkbox" disabled={busy} checked={bound.includes(k.id)} onChange={e => {
      const next = e.target.checked ? [...bound, k.id] : bound.filter(id => id !== k.id);
      void perform(async () => { const result = await apiRequest<{ kb_ids: string[] }>(`/workspaces/${workspaceId}/knowledge-bindings`, { method: 'PUT', body: { kb_ids: next } }); setBound(result.kb_ids); });
    }} />{k.name}</label>)}</> : <>
      <select aria-label="归档目标知识库" value={target} disabled={busy || !!proposal} onChange={e => setTarget(e.target.value)}><option value="">选择知识库</option>{kbs.map(k => <option key={k.id} value={k.id}>{k.name}</option>)}</select>
      {!proposal ? <button disabled={!target || busy} onClick={() => void perform(async () => { setProposal(await apiRequest(`/workspaces/${workspaceId}/archive-proposals`, { method: 'POST', body: { kb_id: target, artifact_id: artifactId } })); })}>准备归档</button> : proposal.status === 'committed' ? <p>已归档，副本独立保留。</p> : <div><p>将保存当前成果及来源快照到所选知识库。对话和运行日志不会自动归档。</p><button disabled={busy} onClick={() => setProposal(null)}>取消</button><button disabled={busy} onClick={() => void perform(async () => { setProposal(await apiRequest(`/archive-proposals/${proposal.id}/commit`, { method: 'POST' })); })}>确认归档</button></div>}
    </>}{notice && <p role="status">{notice}</p>}
  </details>;
}
