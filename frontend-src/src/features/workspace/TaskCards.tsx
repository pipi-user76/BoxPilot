import { useState } from 'react';
import { CreateTaskForm, type TaskDraft } from '../tasks/CreateTaskForm';
import { apiRequest } from '../../api/client';
import type { CreateTaskRequest, TaskType } from '../../types';
import '../tasks/tasks.css';

export interface SavedTaskCard { draft_id: string; prompt: string; capability: string }
const CARDS: Array<{ type: TaskType; title: string; detail: string; mode?: 'deep_research' }> = [
  { type: 'WEB_DIGEST', title: '网页整理', detail: '导读、字段提取与原文依据' },
  { type: 'WEB_COMPARE', title: '多网页对比', detail: '同维度比较、差异与来源' },
  { type: 'CSV_ANALYSIS', title: '数据分析', detail: '全量统计、图表与分析报告' },
  { type: 'REPO_CHECK', title: '代码仓库', detail: '仓库体检与架构导读' },
  { type: 'WEB_ACCEPTANCE', title: '网页验收', detail: '规则检查、问题清单与证据' },
  { type: 'WEB_DIGEST', title: '深度研究', detail: '围绕问题开展多源研究', mode: 'deep_research' },
];

export function TaskCards({ disabled, onConfigured }: { disabled: boolean; onConfigured: (card: SavedTaskCard, files: File[]) => void }) {
  const [selected, setSelected] = useState<(typeof CARDS)[number] | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  async function save(draft: TaskDraft) {
    if (saving) return;
    setSaving(true); setError('');
    try {
      let workflows: CreateTaskRequest[] = [];
      const files = draft.mode === 'csv' ? draft.files : [];
      if (draft.mode === 'single') workflows = [draft.payload];
      if (draft.mode === 'batch') workflows = draft.payload.targets.map(target => ({ task_type: draft.task_type, params: { ...(draft.payload.inspection_params || {}), [draft.task_type === 'REPO_CHECK' ? 'repo_url' : 'url']: target } }));
      if (workflows.length > 10) throw new Error('每张卡片最多配置 10 个独立目标，请减少目标后保存。');
      const card = await apiRequest<SavedTaskCard>('/work-drafts', { method: 'POST', body: { capability: draft.task_type, workflows, filenames: files.map(file => file.name) } });
      onConfigured(card, files); setSelected(null);
    } catch (e) { setError(e instanceof Error ? e.message : '配置保存失败，表单内容已保留'); }
    finally { setSaving(false); }
  }
  return <section className="conversation-task-cards"><h2>快捷任务</h2><p>填写卡片，保存为提示词和后端配置；发送后在会话中执行。</p><div className="conversation-task-grid">{CARDS.map(card => <button key={card.title} type="button" disabled={disabled} onClick={() => { setSelected(card); setError(''); }}><strong>{card.title}</strong><span>{card.detail}</span></button>)}</div>
    {selected && <div className="tp-modal-backdrop"><div className="tp-modal is-wide" role="dialog" aria-label={`${selected.title}任务配置`} aria-modal="true"><header className="tp-modal-head"><h2>{selected.title}任务配置</h2><button type="button" disabled={saving} aria-label="关闭任务卡片" onClick={() => setSelected(null)}>×</button></header><div className="tp-modal-body">{saving && <p role="status">正在同步配置到后端…</p>}{error && <p role="alert">{error}</p>}<CreateTaskForm key={selected.title} defaultType={selected.type} defaultDigestMode={selected.mode} lockType draftSubmitLabel="保存并填入对话框" onCancel={() => { if (!saving) setSelected(null); }} onSuccess={() => {}} onDraft={draft => void save(draft)} /></div></div></div>}
  </section>;
}
