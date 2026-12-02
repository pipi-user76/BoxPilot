import { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { TaskCards, type SavedTaskCard } from './TaskCards';
import { workspaceApi } from '../../api';

export const pendingKey = (id: string) => `boxpilot.pending.${id}`;

export function StartConversation() {
  const navigate = useNavigate();
  const promptInput = useRef<HTMLInputElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [prompt, setPrompt] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [createdId, setCreatedId] = useState('');
  const [card, setCard] = useState<SavedTaskCard | null>(null);
  const [confirmEdited, setConfirmEdited] = useState(false);
  const [uploaded, setUploaded] = useState<Set<number>>(new Set());
  async function start() {
    if (busy || !prompt.trim() || (card && card.prompt !== prompt && !confirmEdited)) return;
    setBusy(true); setError('');
    try {
      const text = prompt.trim();
      if (text.length > 4000) throw new Error('当前单条任务提示词最多 4000 字，请将长篇要求作为资料上传。');
      const workspace = createdId || (await workspaceApi.create(text.split('\n')[0].slice(0, 45))).id;
      setCreatedId(workspace);
      const completed = new Set(uploaded);
      for (const [index, file] of files.entries()) {
        if (completed.has(index)) continue;
        await workspaceApi.uploadResource(workspace, file);
        completed.add(index); setUploaded(new Set(completed));
      }
      sessionStorage.setItem(pendingKey(workspace), JSON.stringify({ prompt: text, requestId: crypto.randomUUID(), draftId: card?.draft_id }));
      navigate(`/agent?workspace=${encodeURIComponent(workspace)}`);
    } catch (e) { setError(e instanceof Error ? e.message : '创建会话失败，输入与上传进度已保留'); }
    finally { setBusy(false); }
  }
  return <section className="conversation-start">
    <span className="conversation-eyebrow">BOXPILOT · CLOUD AGENT</span>
    <h1>描述目标，让工作开始。</h1><p>上传提示词与资料，在独立会话中分析、执行、追问与交付。</p>
    <form onSubmit={e => { e.preventDefault(); void start(); }}>
      <textarea aria-label="任务提示词" placeholder="例如：分析这两份 CSV 的变化，给出结论、图表和完整报告。" value={prompt} disabled={busy} onChange={e => { setPrompt(e.target.value); setConfirmEdited(false); }} onKeyDown={e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void start(); } }} />
      {card && <div className="conversation-bound-card"><strong>任务卡片已保存并同步后端</strong><span>发送后按已保存参数执行，在云端会话展示进度和成果。</span><button type="button" disabled={busy || !!createdId} onClick={() => setCard(null)}>移除卡片配置</button></div>}
      {card && card.prompt !== prompt && <label className="conversation-confirm"><input type="checkbox" checked={confirmEdited} onChange={e => setConfirmEdited(e.target.checked)} />提示词已修改，确认仍使用已保存的卡片参数；修改地址或规则请重新配置卡片。</label>}
      <div className="conversation-start-files">{files.map((file, index) => <span key={index}>{file.name}{uploaded.has(index) ? ' · 已上传' : ''}{!createdId && <button type="button" aria-label={`移除 ${file.name}`} onClick={() => setFiles(files.filter((_, i) => i !== index))}>×</button>}</span>)}</div>
      <div className="conversation-start-actions"><button type="button" disabled={busy || !!createdId} onClick={() => promptInput.current?.click()}>上传提示词</button><button type="button" disabled={busy || !!createdId} onClick={() => fileInput.current?.click()}>添加资料</button><small>Ctrl / ⌘ + Enter 开始</small><button type="submit" className="conversation-primary" disabled={busy || !prompt.trim() || (!!card && card.prompt !== prompt && !confirmEdited)}>{busy ? '正在准备会话…' : '开始执行 →'}</button></div>
      <input ref={promptInput} type="file" hidden accept=".txt,.md" aria-label="上传提示词文件" onChange={e => {
        const file = e.target.files?.[0];
        if (file) void file.text().then(text => { setPrompt(text); setError(''); }).catch(() => setError('提示词读取失败，请选择 UTF-8 的 TXT 或 Markdown 文件。'));
        e.target.value = '';
      }} />
      <input ref={fileInput} type="file" hidden multiple aria-label="添加会话资料" onChange={e => { setFiles(prev => [...prev, ...Array.from(e.target.files || [])]); e.target.value = ''; }} />
      {error && <p className="conversation-error" role="alert">{error}</p>}
    </form>
    <TaskCards disabled={busy || !!createdId} onConfigured={(next, selectedFiles) => { setCard(next); setPrompt(next.prompt); setConfirmEdited(false); setFiles(prev => [...new Set([...prev, ...selectedFiles])]); setError(''); }} />
    <div className="conversation-capabilities"><span>数据分析与图表</span><span>网页研究与对比</span><span>仓库检查与架构导读</span><span>文档理解</span><span>知识检索</span></div>
    <p className="conversation-start-note">按目标自动调用能力，过程和成果在同一会话中展示。不同会话的资料与上下文独立。</p>
  </section>;
}
