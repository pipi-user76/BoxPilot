import { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { workspaceApi } from '../api';
import { MarkdownContent } from '../components/MarkdownContent';
import { SplitPane } from '../components/SplitPane';
import { EChartsArtifactCard } from '../features/workspace/EChartsArtifactCard';
import { RunProgress } from '../features/workspace/RunProgress';
import { KnowledgePanel } from '../features/workspace/KnowledgePanel';
import { pendingKey, StartConversation } from '../features/workspace/StartConversation';
import type { AgentArtifactRecord, AgentRunRecord, WorkspaceRecord, WorkspaceResourceRecord } from '../types';
import '../features/workspace/conversation.css';

type Bundle = { resources: WorkspaceResourceRecord[]; runs: AgentRunRecord[]; artifacts: AgentArtifactRecord[] };
type Live = { prompt: string; runId?: string; events: import('../api/workspace').WorkspaceStreamEvent[]; error?: string; phase: string; startedAt: number };

export function WorkspacePage() {
  const [params] = useSearchParams();
  const requestedId = params.get('workspace') || '';
  const [sessions, setSessions] = useState<WorkspaceRecord[]>([]);
  const [activeId, setActiveId] = useState('');
  const activeRef = useRef('');
  const [bundles, setBundles] = useState<Record<string, Bundle>>({});
  const [lives, setLives] = useState<Record<string, Live>>({});
  const controllers = useRef(new Map<string, AbortController>());
  const started = useRef(new Set<string>());
  const [question, setQuestion] = useState('');
  const [error, setError] = useState('');
  const [tab, setTab] = useState<'artifacts' | 'resources'>('artifacts');
  const [preview, setPreview] = useState<{ artifact: AgentArtifactRecord; content: string; truncated?: boolean } | null>(null);
  const [tier, setTier] = useState<'auto' | 'fast' | 'strong'>('auto');
  const [mode, setMode] = useState<'reply' | 'report'>('report');
  const uploadInput = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState(false);
  const bundle = bundles[activeId];
  const live = lives[activeId];
  activeRef.current = activeId;

  const refresh = useCallback(async (id: string) => {
    const [resources, runs, artifacts] = await Promise.all([workspaceApi.listResources(id), workspaceApi.listRuns(id, 'default'), workspaceApi.listArtifacts(id)]);
    setBundles(prev => ({ ...prev, [id]: { resources, runs, artifacts } }));
  }, []);

  useEffect(() => {
    let current = true;
    void workspaceApi.list().then(list => {
      if (!current) return;
      setSessions(list);
      const selected = list.find(s => s.id === requestedId) || list[0];
      setActiveId(selected?.id || '');
      if (requestedId && !list.some(s => s.id === requestedId)) setError('此会话不存在或无权访问。');
    }).catch(e => { if (current) setError(e instanceof Error ? e.message : '会话读取失败'); });
    return () => { current = false; };
  }, [requestedId]);

  useEffect(() => {
    setPreview(null); setQuestion(''); setError('');
    if (activeId) void refresh(activeId).catch(e => setError(e instanceof Error ? e.message : '会话读取失败'));
  }, [activeId, refresh]);

  const send = useCallback(async (id: string, prompt: string, requestId: string, draftId?: string) => {
    if (!prompt.trim() || controllers.current.has(id)) return;
    const controller = new AbortController();
    controllers.current.set(id, controller);
    setLives(prev => ({ ...prev, [id]: { prompt, events: [], phase: '正在识别任务与匹配 Skill…', startedAt: Date.now() } }));
    if (activeRef.current === id) { setQuestion(''); setError(''); }
    try {
      await workspaceApi.streamRun(id, { question: prompt, conversation_id: 'default', model_tier: tier, delivery_mode: mode, request_id: requestId, draft_id: draftId }, event => {
        if (event.event === 'run_started') {
          sessionStorage.removeItem(pendingKey(id));
          setLives(prev => ({ ...prev, [id]: { ...prev[id], runId: String(event.data.run_id), phase: '正在处理任务' } }));
        } else if (['skill_activated', 'tool_call', 'tool_result', 'execution_progress', 'graph_node', 'budget_wrapup'].includes(event.event)) {
          setLives(prev => ({ ...prev, [id]: { ...prev[id], events: [...(prev[id]?.events || []), event] } }));
        } else if (event.event === 'error') {
          setLives(prev => ({ ...prev, [id]: { ...prev[id], error: String(event.data.message || '执行失败') } }));
          if (activeRef.current === id) setError(String(event.data.message || '执行失败'));
        }
      }, controller.signal);
    } catch (e) {
      if ((e as Error).name !== 'AbortError' && activeRef.current === id) { setError(e instanceof Error ? e.message : '连接中断，已执行记录会保留'); setQuestion(prompt); }
    } finally {
      controllers.current.delete(id);
      setLives(prev => { const next = { ...prev }; delete next[id]; return next; });
      await refresh(id).catch(() => { if (activeRef.current === id) setError('执行记录读取失败，请刷新会话。'); });
    }
  }, [tier, mode, refresh]);

  useEffect(() => {
    if (!activeId || !bundle || started.current.has(activeId)) return;
    const pending = sessionStorage.getItem(pendingKey(activeId));
    if (!pending) return;
    try {
      const data = JSON.parse(pending) as { prompt: string; requestId: string; draftId?: string };
      if (!data.prompt || !data.requestId) throw new Error('invalid');
      started.current.add(activeId);
      void send(activeId, data.prompt, data.requestId, data.draftId);
    } catch { setError('首次任务读取失败，请在输入框重新发送。'); }
  }, [activeId, bundle, send]);

  useEffect(() => {
    if (!activeId || !bundle?.runs.some(r => r.status === 'running' || r.status === 'queued') || live) return;
    const timer = window.setInterval(() => { void refresh(activeId).catch(() => {}); }, 2000);
    return () => window.clearInterval(timer);
  }, [activeId, bundle, live, refresh]);

  async function upload(files: File[]) {
    if (!activeId || uploading) return;
    const id = activeId;
    setUploading(true); setError('');
    try { for (const file of files) await workspaceApi.uploadResource(id, file); await refresh(id); }
    catch (e) { setError(e instanceof Error ? e.message : '上传失败'); }
    finally { setUploading(false); }
  }
  async function openArtifact(artifact: AgentArtifactRecord) {
    const id = activeId;
    try { const data = await workspaceApi.artifactContent(id, artifact.id); if (activeRef.current === id) setPreview({ artifact, content: data.content, truncated: data.truncated }); }
    catch (e) { setError(e instanceof Error ? e.message : '成果读取失败'); }
  }
  const sortedRuns = [...(bundle?.runs || [])].sort((a, b) => a.created_at.localeCompare(b.created_at));
  const primaryArtifacts = [...(bundle?.artifacts || [])].sort((a, b) => Number(b.kind === 'markdown') - Number(a.kind === 'markdown'));
  const session = sessions.find(s => s.id === activeId);
  const waiting = !!live || !!bundle?.runs.some(r => ['running', 'queued'].includes(r.status));
  const chat = <div className="conversation-thread" onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); void upload(Array.from(e.dataTransfer.files)); }}>
    <div className="conversation-messages" aria-live="polite">
      {sortedRuns.length === 0 && !live && <div className="conversation-empty"><h2>从目标到成果，在这里完成</h2><p>直接描述需求，或上传资料。Agent 会匹配 Skill、检索资料、运行程序并交付结果。</p></div>}
      {sortedRuns.filter(run => run.id !== live?.runId).map(run => <article key={run.id} className="conversation-turn"><div className="conversation-user">{run.question}</div><div className="conversation-answer"><span className="conversation-speaker">BoxPilot</span>{run.answer ? <MarkdownContent content={run.answer} /> : <p>{['queued', 'running'].includes(run.status) ? '任务正在执行，正在同步进度…' : run.error_message || '本次未获得有效回答。'}</p>}{run.error_message && run.answer && <p role="alert">{run.error_message}</p>}{run.delivery?.status === 'partial' && <p className="conversation-notice">交付尚有缺项：{run.delivery.missing?.join('、') || '部分证据需要复核'}</p>}{run.artifacts.length > 0 && <div className="conversation-result-links">{run.artifacts.map(art => <button key={art.id} onClick={() => void openArtifact(art)}>{art.kind === 'markdown' ? '阅读报告' : art.kind === 'echarts' ? '查看图表' : '查看成果'}</button>)}</div>}<RunProgress events={run.events?.map(event => ({ event: event.event_type, data: event.payload })) || []} running={['running', 'queued'].includes(run.status)} startedAt={Date.parse(run.created_at)} /><details><summary>证据与运行详情</summary><p>{run.steps_used} 次工具步骤 · {run.model_used}</p>{run.evidences.map(ev => <p key={ev.evidence_id}>{ev.filename} · {ev.locator}</p>)}</details></div></article>)}
      {live && <article className="conversation-turn"><div className="conversation-user">{live.prompt}</div><RunProgress events={live.events} running startedAt={live.startedAt} /></article>}
    </div>
    <form className="conversation-composer" onSubmit={e => { e.preventDefault(); if (activeId && question.trim()) void send(activeId, question.trim(), crypto.randomUUID()); }}>
      {error && <p role="alert" className="conversation-error">{error}</p>}
      <textarea aria-label="会话任务或追问" value={question} maxLength={4000} onChange={e => setQuestion(e.target.value)} placeholder="继续说明目标、补充要求，或追问已有成果…" disabled={uploading} onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); if (question.trim() && !waiting) void send(activeId, question.trim(), crypto.randomUUID()); } }} />
      <div><button type="button" disabled={uploading} onClick={() => uploadInput.current?.click()}>{uploading ? '上传中…' : '+ 添加资料'}</button><span>{bundle?.resources.length || 0} 份会话资料</span>{waiting ? <button type="button" onClick={() => { if (live?.runId) void workspaceApi.cancelRun(activeId, live.runId); controllers.current.get(activeId)?.abort(); }}>停止执行</button> : <button type="submit" className="conversation-primary" disabled={!question.trim() || uploading}>发送执行 ↑</button>}</div>
      <input type="file" hidden multiple ref={uploadInput} aria-label="上传会话资料" onChange={e => { void upload(Array.from(e.target.files || [])); e.target.value = ''; }} />
    </form>
  </div>;
  const results = <aside className="conversation-results"><nav><button className={tab === 'artifacts' ? 'active' : ''} onClick={() => setTab('artifacts')}>成果 {primaryArtifacts.length}</button><button className={tab === 'resources' ? 'active' : ''} onClick={() => setTab('resources')}>资料 {bundle?.resources.length || 0}</button></nav><div className="conversation-results-scroll">
    {preview && <section><div className="conversation-result-heading"><h3>{preview.artifact.kind === 'markdown' ? '报告预览' : '成果预览'}</h3><button onClick={() => setPreview(null)}>关闭</button></div>{preview.truncated && <p>当前为截断预览，可下载完整内容。</p>}{preview.artifact.kind === 'echarts' ? <EChartsArtifactCard title="分析图表" jsonContent={preview.content} /> : preview.artifact.kind === 'markdown' ? <MarkdownContent content={preview.content} /> : <pre>{preview.content || '请下载后查看此文件。'}</pre>}<a href={workspaceApi.artifactDownloadUrl(activeId, preview.artifact.id)} download>下载完整成果</a>{['markdown', 'csv'].includes(preview.artifact.kind) && <KnowledgePanel workspaceId={activeId} artifactId={preview.artifact.id} />}</section>}
    {tab === 'artifacts' ? primaryArtifacts.length ? primaryArtifacts.map(art => <button className="conversation-artifact" key={art.id} onClick={() => void openArtifact(art)}><strong>{art.kind === 'markdown' ? '分析报告' : art.kind === 'echarts' ? '交互图表' : '结果文件'}</strong><small>{art.filename}</small></button>) : <div className="conversation-results-empty"><h3>成果会出现在这里</h3><p>报告、图表和结果文件可在此阅读、下载并归档。</p></div> : <>{activeId && <KnowledgePanel key={activeId} workspaceId={activeId} initialKbId={params.get('knowledge') || undefined} />}{bundle?.resources.map(resource => <div className="conversation-resource" key={resource.id}><strong>{resource.title}</strong><p>{resource.brief}</p></div>)}<button onClick={() => uploadInput.current?.click()}>上传更多资料</button></>}
  </div></aside>;
  return <div className="conversation-app"><main className="conversation-main">{activeId ? <><header className="conversation-header"><div><strong>{session?.name || '云端工作台'}</strong><small>独立资料 · 持续对话 · 成果交付</small></div><details><summary>执行设置</summary><label>交付方式<select aria-label="交付方式" value={mode} onChange={e => setMode(e.target.value as 'reply' | 'report')}><option value="report">报告与成果</option><option value="reply">简洁回答</option></select></label><label>模型<select aria-label="模型路由挡位" value={tier} onChange={e => setTier(e.target.value as typeof tier)}><option value="auto">自动</option><option value="fast">快速</option><option value="strong">深入</option></select></label></details></header><div className="conversation-work-area"><SplitPane id="conversation-results" left={chat} right={results} rightOpen initialLeftWidth={760} minLeftWidth={340} ariaLabel="调整对话与成果区域" /></div></> : <><StartConversation />{error && <p role="alert">{error}</p>}</>}</main></div>;
}
