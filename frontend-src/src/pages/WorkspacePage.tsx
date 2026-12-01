import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { workspaceApi } from '../api';
import { SplitPane } from '../components/SplitPane';
import { EChartsArtifactCard } from '../features/workspace/EChartsArtifactCard';
import '../features/workspace/workspace.css';
import type {
  AgentArtifactRecord,
  AgentRunRecord,
  SkillMetaRecord,
  WorkspaceMemoryRecord,
  WorkspaceRecord,
  WorkspaceResourceRecord,
  WorkspaceWikiPageRecord,
} from '../types';

type SideTab = 'resources' | 'wiki' | 'artifacts' | 'memory' | 'skills';

const SKILL_QUICK_PROMPTS: Record<string, Array<{ label: string; prompt: string }>> = {
  'repo-wiki-guide': [
    { label: '架构与启动调用链', prompt: '请结合 repo-map.json 和核心源码，讲清这个项目整体如何启动运行、前后端如何通信' },
    { label: '数据流与持久化', prompt: '请梳理这个仓库的数据流转与持久化存储位置，标注真实文件路径与行号' },
    { label: '新增功能修改指南', prompt: '如果我要在这个项目里新增一个功能模块或接口，应该修改哪些文件？' },
  ],
  'web-deep-research': [
    { label: '多源观点交叉对比', prompt: '请对工作空间内所有网页资料开展交叉对比，输出带 [来源] 标注的结论与分歧点' },
    { label: '识别信息缺口', prompt: '当前已收集资料还缺少哪些关键事实或数据支撑？请列出信息缺口' },
    { label: '生成专题研报', prompt: '请整合所有网页资料并发布一份结构清晰的专题研究报告' },
  ],
  'csv-data-analyst': [
    { label: '全量统计与异常检测', prompt: '用 Python 统计工作空间内 CSV 文件的行数、缺失值、关键指标与异常值' },
    { label: '生成 ECharts 趋势图', prompt: '分析 CSV 数据趋势并发布一份可交互的 .echarts.json 可视化图表产物' },
    { label: '分组汇总洞察', prompt: '按核心维度对 CSV 做分组聚合统计，并用中文总结前 3 条业务洞察' },
  ],
  'task-evidence-investigator': [
    { label: '故障根因溯源', prompt: '结合失败日志与检查报告定位根因，标注具体文件与证据编号，不要修改原始验收结论' },
    { label: '生成修复优先级清单', prompt: '按严重程度整理一份可直接交给开发的缺陷修复工单清单' },
    { label: '复核未覆盖项', prompt: '列出本次任务报告中仍需人工复核或证据缺失的检查项' },
  ],
};

interface LiveStep {
  step: number;
  name: string;
  arguments?: Record<string, unknown>;
  ok?: boolean;
  duration_ms?: number;
  preview?: string;
}

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

export const WorkspacePage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const [workspaces, setWorkspaces] = useState<WorkspaceRecord[]>([]);
  const [activeWsId, setActiveWsId] = useState<string>('');
  const [resources, setResources] = useState<WorkspaceResourceRecord[]>([]);
  const [selectedResourceIds, setSelectedResourceIds] = useState<string[]>([]);
  const [skills, setSkills] = useState<SkillMetaRecord[]>([]);
  const [memory, setMemory] = useState<WorkspaceMemoryRecord | null>(null);
  const [memoryDraft, setMemoryDraft] = useState<string>('');
  const [memoryStatus, setMemoryStatus] = useState<string>('');
  const [wikiPages, setWikiPages] = useState<WorkspaceWikiPageRecord[]>([]);
  const [activeWikiSlug, setActiveWikiSlug] = useState<string>('overview');
  const [wikiDraft, setWikiDraft] = useState<string>('');
  const [wikiTopic, setWikiTopic] = useState<string>('');
  const [wikiStatus, setWikiStatus] = useState<string>('');
  const [wikiBusy, setWikiBusy] = useState<boolean>(false);
  const [artifacts, setArtifacts] = useState<AgentArtifactRecord[]>([]);
  const [runs, setRuns] = useState<AgentRunRecord[]>([]);
  const [sideTab, setSideTab] = useState<SideTab>('resources');

  const [question, setQuestion] = useState('');
  const [modelTier, setModelTier] = useState<'auto' | 'fast' | 'strong'>('auto');
  const [preferredSkill, setPreferredSkill] = useState<string>('');
  const [running, setRunning] = useState(false);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [liveQuestion, setLiveQuestion] = useState<string>('');
  const [liveSteps, setLiveSteps] = useState<LiveStep[]>([]);
  const [liveSkills, setLiveSkills] = useState<string[]>([]);
  const [liveNode, setLiveNode] = useState<string>('');
  const [liveNotice, setLiveNotice] = useState<string>('');
  const [errorMsg, setErrorMsg] = useState<string>('');
  const [dragOver, setDragOver] = useState(false);

  const [previewFile, setPreviewFile] = useState<{
    title: string;
    content: string;
    kind: string;
    artifactId?: string;
  } | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const loadWorkspaceBundle = useCallback(async (wsId: string) => {
    const [resList, skillList, mem, artList, runList, wikis] = await Promise.all([
      workspaceApi.listResources(wsId),
      workspaceApi.listSkills(wsId),
      workspaceApi.getMemory(wsId),
      workspaceApi.listArtifacts(wsId),
      workspaceApi.listRuns(wsId, 'default'),
      workspaceApi.listWiki(wsId).catch(() => [] as WorkspaceWikiPageRecord[]),
    ]);
    setResources(resList);
    setSkills(skillList);
    setMemory(mem);
    setMemoryDraft(mem.content);
    setArtifacts(artList);
    setRuns(runList);
    setWikiPages(wikis);
    if (wikis.length > 0) {
      const target = wikis.find((w) => w.slug === activeWikiSlug) || wikis[0];
      setActiveWikiSlug(target.slug);
      setWikiDraft(target.content);
    } else {
      setWikiDraft('');
    }
  }, [activeWikiSlug]);

  useEffect(() => {
    let mounted = true;
    workspaceApi
      .list()
      .then((list) => {
        if (!mounted) return;
        setWorkspaces(list);
        const paramWs = searchParams.get('workspace');
        const paramRes = searchParams.get('resource');
        const paramSkill = searchParams.get('skill');
        const chosen = list.find((w) => w.id === paramWs) || list[0];
        if (chosen) {
          setActiveWsId(chosen.id);
          if (paramRes) setSelectedResourceIds([paramRes]);
          if (paramSkill) setPreferredSkill(paramSkill);
        }
      })
      .catch((err) => {
        if (mounted) setErrorMsg(err instanceof Error ? err.message : '加载工作空间失败');
      });
    return () => {
      mounted = false;
    };
  }, [searchParams]);

  useEffect(() => {
    if (!activeWsId) return;
    loadWorkspaceBundle(activeWsId).catch((err) => {
      setErrorMsg(err instanceof Error ? err.message : '加载工作空间数据失败');
    });
  }, [activeWsId, loadWorkspaceBundle]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView?.({ behavior: 'smooth' });
  }, [runs.length, liveSteps.length]);

  const handleUploadFiles = async (files: FileList | File[]) => {
    if (!activeWsId) return;
    setErrorMsg('');
    const list = Array.from(files);
    for (const f of list) {
      try {
        await workspaceApi.uploadResource(activeWsId, f);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : `上传 ${f.name} 失败`);
      }
    }
    await loadWorkspaceBundle(activeWsId);
  };

  const handleCreateWorkspace = async () => {
    const name = window.prompt('输入新云端工作空间名称：');
    if (!name || !name.trim()) return;
    try {
      const created = await workspaceApi.create(name.trim());
      setWorkspaces((prev) => [created, ...prev]);
      setActiveWsId(created.id);
      setSelectedResourceIds([]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '创建工作空间失败');
    }
  };

  const handleSaveMemory = async () => {
    if (!activeWsId) return;
    setMemoryStatus('保存中…');
    try {
      const updated = await workspaceApi.updateMemory(activeWsId, memoryDraft);
      setMemory(updated);
      setMemoryDraft(updated.content);
      setMemoryStatus('已保存');
      window.setTimeout(() => setMemoryStatus(''), 2000);
    } catch (err) {
      setMemoryStatus(err instanceof Error ? err.message : '保存失败');
    }
  };

  const handleGenerateWiki = async () => {
    if (!activeWsId || wikiBusy) return;
    setWikiBusy(true);
    setWikiStatus('正在基于 L1 目录与 L3 资料生成/更新专题 Wiki…');
    try {
      const page = await workspaceApi.generateWiki(activeWsId, {
        slug: activeWikiSlug || 'overview',
        topic: wikiTopic.trim(),
        resource_ids: selectedResourceIds.length > 0 ? selectedResourceIds : null,
      });
      setActiveWikiSlug(page.slug);
      setWikiDraft(page.content);
      const list = await workspaceApi.listWiki(activeWsId);
      setWikiPages(list);
      setWikiStatus('专题 Wiki 已更新');
      window.setTimeout(() => setWikiStatus(''), 2500);
    } catch (err) {
      setWikiStatus(err instanceof Error ? err.message : '生成 Wiki 失败');
    } finally {
      setWikiBusy(false);
    }
  };

  const handleSaveWiki = async () => {
    if (!activeWsId || wikiBusy) return;
    setWikiBusy(true);
    setWikiStatus('保存中…');
    try {
      const page = await workspaceApi.saveWiki(activeWsId, activeWikiSlug || 'overview', wikiDraft);
      setWikiDraft(page.content);
      const list = await workspaceApi.listWiki(activeWsId);
      setWikiPages(list);
      setWikiStatus('已保存');
      window.setTimeout(() => setWikiStatus(''), 2000);
    } catch (err) {
      setWikiStatus(err instanceof Error ? err.message : '保存 Wiki 失败');
    } finally {
      setWikiBusy(false);
    }
  };

  const handlePreviewResource = async (resId: string, filename: string) => {
    if (!activeWsId) return;
    try {
      const data = await workspaceApi.previewResourceFile(activeWsId, resId, filename);
      setPreviewFile({ title: filename, content: data.content, kind: data.kind });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '预览文件失败');
    }
  };

  const handlePreviewArtifact = async (art: AgentArtifactRecord) => {
    if (!activeWsId) return;
    try {
      const data = await workspaceApi.artifactContent(activeWsId, art.id);
      setPreviewFile({
        title: art.filename,
        content: data.content,
        kind: art.kind,
        artifactId: art.id,
      });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '加载产物失败');
    }
  };

  const handleDeleteResource = async (resId: string) => {
    if (!activeWsId) return;
    try {
      await workspaceApi.deleteResource(activeWsId, resId);
      setSelectedResourceIds((prev) => prev.filter((id) => id !== resId));
      await loadWorkspaceBundle(activeWsId);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '删除资料失败');
    }
  };

  const handleSend = async (customText?: string) => {
    const prompt = (customText ?? question).trim();
    if (!prompt || !activeWsId || running) return;
    setErrorMsg('');
    setRunning(true);
    setLiveQuestion(prompt);
    setLiveSteps([]);
    setLiveSkills([]);
    setLiveNotice('');
    setQuestion('');

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await workspaceApi.streamRun(
        activeWsId,
        {
          question: prompt,
          conversation_id: 'default',
          resource_ids: selectedResourceIds.length > 0 ? selectedResourceIds : null,
          preferred_skill: preferredSkill || null,
          model_tier: modelTier,
        },
        (ev) => {
          if (ev.event === 'run_started') {
            setActiveRunId(String(ev.data.run_id || ''));
          } else if (ev.event === 'graph_node') {
            setLiveNode(String(ev.data.node || ''));
          } else if (ev.event === 'skill_activated') {
            const name = String(ev.data.skill || '');
            if (name) {
              setLiveSkills((prev) => (prev.includes(name) ? prev : [...prev, name]));
            }
          } else if (ev.event === 'tool_call') {
            const step = Number(ev.data.step || 0);
            setLiveSteps((prev) => [
              ...prev,
              {
                step,
                name: String(ev.data.name || ''),
                arguments: (ev.data.arguments || {}) as Record<string, unknown>,
              },
            ]);
          } else if (ev.event === 'tool_result') {
            const step = Number(ev.data.step || 0);
            setLiveSteps((prev) =>
              prev.map((item) =>
                item.step === step
                  ? {
                      ...item,
                      ok: Boolean(ev.data.ok),
                      duration_ms: Number(ev.data.duration_ms || 0),
                      preview: String(ev.data.preview || ''),
                    }
                  : item,
              ),
            );
          } else if (ev.event === 'budget_wrapup') {
            setLiveNotice(String(ev.data.message || '已触达软预算，正在生成最终结论…'));
          } else if (ev.event === 'error') {
            setErrorMsg(String(ev.data.message || '执行出错'));
          }
        },
        controller.signal,
      );
    } catch (err) {
      if ((err as Error).name !== 'AbortError') {
        setErrorMsg(err instanceof Error ? err.message : '请求失败');
      }
    } finally {
      setRunning(false);
      setActiveRunId(null);
      setLiveQuestion('');
      setLiveSteps([]);
      setLiveSkills([]);
      setLiveNode('');
      setLiveNotice('');
      abortRef.current = null;
      await loadWorkspaceBundle(activeWsId);
    }
  };

  const handleCancel = async () => {
    if (activeWsId && activeRunId) {
      workspaceApi.cancelRun(activeWsId, activeRunId).catch(() => {});
    }
    abortRef.current?.abort();
  };

  const toggleSelectResource = (resId: string) => {
    setSelectedResourceIds((prev) =>
      prev.includes(resId) ? prev.filter((id) => id !== resId) : [...prev, resId],
    );
  };

  const leftPane = (
    <div className="ws-chat-pane">
      <div className="ws-messages">
        {runs.length === 0 && !running ? (
          <div className="ws-empty">
            <h3>云端 Agent 工作空间</h3>
            <p>
              支持拖拽上传 CSV / PDF / Markdown / 代码文档，或从任务详情页一键导入。
              <br />
              内置 LangGraph 状态图（SqliteSaver 断点持久化）+ 6 项 Token/循环防线 + L0–L3 四层知识空间与 6 个按需 Skill。
            </p>
            <div className="ws-quick-prompts">
              {(SKILL_QUICK_PROMPTS[preferredSkill] || [
                { label: '查询可用 CSV 分析技能', prompt: '如果我要进行 csv 文档分析，我可以使用哪个仓库的技能？' },
                { label: '概览工作空间资料', prompt: '概览当前工作空间里的全部资料和主要文件' },
                { label: '全量 CSV 统计分析', prompt: '用 Python 统计工作空间内 CSV 文件的行数、缺失值和关键指标' },
              ]).map((item) => (
                <button
                  key={item.label}
                  type="button"
                  className="ws-chip"
                  onClick={() => handleSend(item.prompt)}
                >
                  {item.label}
                </button>
              ))}
            </div>
          </div>
        ) : (
          runs.map((run) => {
            const toolCalls = run.events.filter((e) => e.event_type === 'tool_call');
            const totalTokens = run.token_usage?.total_tokens ?? 0;
            const cachedTokens = run.token_usage?.cached_tokens ?? 0;
            return (
              <div key={run.id} className="ws-turn">
                <div className="ws-msg-user">{run.question}</div>
                <div className="ws-msg-assistant">
                  <div className="ws-meta-bar">
                    {run.activated_skills.map((sk) => (
                      <span key={sk} className="ws-badge skill">
                        Skill · {sk}
                      </span>
                    ))}
                    <span className="ws-badge">步数 {run.steps_used}</span>
                    {totalTokens > 0 && (
                      <span className="ws-badge">
                        Tokens {totalTokens}
                        {cachedTokens > 0 ? ` (缓存 ${cachedTokens})` : ''}
                      </span>
                    )}
                    {run.model_used && <span className="ws-badge">{run.model_used}</span>}
                    {run.soft_budget_triggered && (
                      <span className="ws-badge warn">已触发软预算优雅收尾</span>
                    )}
                    {run.status === 'failed' && (
                      <span className="ws-badge warn">执行异常：{run.error_message}</span>
                    )}
                  </div>

                  {toolCalls.length > 0 && (
                    <details className="ws-steps-details">
                      <summary>执行轨迹（{toolCalls.length} 次工具调用，点击展开）</summary>
                      <ol className="ws-step-list">
                        {toolCalls.map((ev) => (
                          <li key={ev.id} className="ws-step-item">
                            <strong>{String(ev.payload.name || '')}</strong>(
                            {JSON.stringify(ev.payload.arguments || {})})
                          </li>
                        ))}
                      </ol>
                    </details>
                  )}

                  <div className="ws-answer-text">
                    {run.answer || run.error_message || '（无输出内容）'}
                  </div>

                  {run.evidences.length > 0 && (
                    <div className="ws-evidence-row">
                      {run.evidences.map((ev) => (
                        <span key={ev.evidence_id} className="ws-badge ok" title={ev.title}>
                          {ev.evidence_id}: {ev.filename} ({ev.locator})
                        </span>
                      ))}
                    </div>
                  )}

                  {run.artifacts.length > 0 && (
                    <div className="ws-evidence-row">
                      {run.artifacts.map((art) => (
                        <button
                          key={art.id}
                          type="button"
                          className="ws-btn"
                          onClick={() => handlePreviewArtifact(art)}
                        >
                          查看产物：{art.filename} ({formatBytes(art.size_bytes)})
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            );
          })
        )}

        {running && (
          <div className="ws-turn">
            <div className="ws-msg-user">{liveQuestion}</div>
            <div className="ws-msg-assistant">
              <div className="ws-meta-bar">
                <span className="ws-badge ok">Agent 执行中…</span>
                {liveNode && <span className="ws-badge">节点 · {liveNode}</span>}
                {liveSkills.map((sk) => (
                  <span key={sk} className="ws-badge skill">
                    Skill · {sk}
                  </span>
                ))}
                {liveNotice && <span className="ws-badge warn">{liveNotice}</span>}
              </div>
              {liveSteps.length > 0 && (
                <details className="ws-steps-details" open>
                  <summary>实时工具调用（{liveSteps.length} 步）</summary>
                  <ol className="ws-step-list">
                    {liveSteps.map((s) => (
                      <li key={s.step} className="ws-step-item">
                        <strong>{s.name}</strong>({JSON.stringify(s.arguments || {})}){' '}
                        {s.ok === undefined
                          ? '运行中…'
                          : s.ok
                            ? `✓ ${s.duration_ms}ms`
                            : '× 拦截/失败'}
                      </li>
                    ))}
                  </ol>
                </details>
              )}
            </div>
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      {errorMsg && (
        <div style={{ padding: '0 16px 8px' }}>
          <div className="ws-error-box">{errorMsg}</div>
        </div>
      )}

      <div
        className={`ws-composer${dragOver ? ' drag-over' : ''}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          if (e.dataTransfer.files?.length) {
            handleUploadFiles(e.dataTransfer.files);
          }
        }}
      >
        <textarea
          className="ws-textarea"
          value={question}
          disabled={running}
          placeholder="输入任务或问题，Enter 发送，Shift + Enter 换行（支持拖拽文档上传）"
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              handleSend();
            }
          }}
        />
        <div className="ws-composer-actions">
          <span>
            {selectedResourceIds.length > 0
              ? `已限定 ${selectedResourceIds.length} 份资料范围`
              : `范围：当前工作空间全部 ${resources.length} 份资料`}
          </span>
          <div className="ws-toolbar-group">
            <input
              ref={fileInputRef}
              type="file"
              hidden
              multiple
              onChange={(e) => {
                if (e.target.files?.length) handleUploadFiles(e.target.files);
                e.target.value = '';
              }}
            />
            <button
              type="button"
              className="ws-btn"
              disabled={running}
              onClick={() => fileInputRef.current?.click()}
            >
              上传资料
            </button>
            {running ? (
              <button type="button" className="ws-btn danger" onClick={handleCancel}>
                停止运行
              </button>
            ) : (
              <button
                type="button"
                className="ws-btn primary"
                disabled={!question.trim() || !activeWsId}
                onClick={() => handleSend()}
              >
                发送执行
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );

  const rightPane = (
    <div className="ws-side-pane">
      <div className="ws-tabs" role="tablist">
        <button
          type="button"
          className={`ws-tab${sideTab === 'resources' ? ' active' : ''}`}
          onClick={() => setSideTab('resources')}
        >
          资料 ({resources.length})
        </button>
        <button
          type="button"
          className={`ws-tab${sideTab === 'wiki' ? ' active' : ''}`}
          onClick={() => setSideTab('wiki')}
        >
          专题 Wiki ({wikiPages.length})
        </button>
        <button
          type="button"
          className={`ws-tab${sideTab === 'artifacts' ? ' active' : ''}`}
          onClick={() => setSideTab('artifacts')}
        >
          产物 ({artifacts.length})
        </button>
        <button
          type="button"
          className={`ws-tab${sideTab === 'memory' ? ' active' : ''}`}
          onClick={() => setSideTab('memory')}
        >
          记忆
        </button>
        <button
          type="button"
          className={`ws-tab${sideTab === 'skills' ? ' active' : ''}`}
          onClick={() => setSideTab('skills')}
        >
          Skills ({skills.length})
        </button>
      </div>

      <div className="ws-side-content">
        {previewFile && (
          <div className="ws-card">
            <div className="ws-card-head">
              <span className="ws-card-title">预览：{previewFile.title}</span>
              <div className="ws-toolbar-group">
                {previewFile.artifactId && activeWsId && (
                  <a
                    className="ws-link-btn"
                    href={workspaceApi.artifactDownloadUrl(activeWsId, previewFile.artifactId)}
                    download
                  >
                    下载
                  </a>
                )}
                <button
                  type="button"
                  className="ws-link-btn"
                  onClick={() => setPreviewFile(null)}
                >
                  关闭
                </button>
              </div>
            </div>
            {previewFile.kind === 'echarts' ? (
              <EChartsArtifactCard title={previewFile.title} jsonContent={previewFile.content} />
            ) : previewFile.kind === 'image' && previewFile.artifactId && activeWsId ? (
              <img
                src={workspaceApi.artifactDownloadUrl(activeWsId, previewFile.artifactId)}
                alt={previewFile.title}
                style={{ maxWidth: '100%', borderRadius: 8 }}
              />
            ) : (
              <pre className="ws-preview-pre">{previewFile.content || '（空文件）'}</pre>
            )}
          </div>
        )}

        {sideTab === 'resources' && (
          <>
            {resources.length === 0 ? (
              <p className="ws-card-brief">暂无资料，可拖拽文件到输入框上传，或在任务详情页点击“转入云端工作空间”。</p>
            ) : (
              resources.map((res) => (
                <div key={res.id} className="ws-card">
                  <div className="ws-card-head">
                    <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                      <input
                        type="checkbox"
                        checked={selectedResourceIds.includes(res.id)}
                        onChange={() => toggleSelectResource(res.id)}
                      />
                      <span className="ws-card-title">{res.title}</span>
                    </label>
                    <button
                      type="button"
                      className="ws-link-btn"
                      onClick={() => handleDeleteResource(res.id)}
                    >
                      移除
                    </button>
                  </div>
                  <div className="ws-meta-bar">
                    <span className="ws-badge">{res.kind}</span>
                    <span className="ws-badge">{res.current_revision}</span>
                  </div>
                  {res.brief && <div className="ws-card-brief">{res.brief}</div>}
                  <div className="ws-file-list">
                    {res.files.map((f) => (
                      <div key={f.path} className="ws-file-row">
                        <button
                          type="button"
                          className="ws-link-btn"
                          onClick={() => handlePreviewResource(res.id, f.path)}
                          title={f.hint || f.path}
                        >
                          {f.path}
                        </button>
                        <span style={{ color: 'var(--muted)' }}>{formatBytes(f.size_bytes)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              ))
            )}
          </>
        )}

        {sideTab === 'wiki' && (
          <div className="ws-card">
            <div className="ws-card-head">
              <span className="ws-card-title">L2 专题知识 Wiki（wiki/{activeWikiSlug}.md）</span>
              <span className="ws-badge">{wikiDraft.length} 字</span>
            </div>
            <p className="ws-card-brief">
              基于 L1 catalog.jsonl 与 L3 资料摘要由用户按需生成/更新，支持直接编辑；Agent 回答综合问题时优先读取本层。
            </p>
            {wikiPages.length > 1 && (
              <div className="ws-meta-bar" style={{ marginBottom: 8 }}>
                {wikiPages.map((pg) => (
                  <button
                    key={pg.slug}
                    type="button"
                    className="ws-link-btn"
                    onClick={() => {
                      setActiveWikiSlug(pg.slug);
                      setWikiDraft(pg.content);
                    }}
                  >
                    {pg.slug}.md
                  </button>
                ))}
              </div>
            )}
            <div style={{ display: 'flex', gap: 6, marginBottom: 8 }}>
              <input
                type="text"
                className="ws-select"
                style={{ flex: 1 }}
                value={wikiTopic}
                onChange={(e) => setWikiTopic(e.target.value)}
                placeholder="可选：聚焦专题主题（留空则汇总全部资料概览）"
              />
              <button
                type="button"
                className="ws-btn primary"
                disabled={wikiBusy || !activeWsId}
                onClick={handleGenerateWiki}
              >
                {wikiBusy ? '生成中…' : '生成/更新 Wiki'}
              </button>
            </div>
            <textarea
              className="ws-memory-editor"
              value={wikiDraft}
              onChange={(e) => setWikiDraft(e.target.value)}
              placeholder="点击上方「生成/更新 Wiki」自动汇总当前工作空间资料，或直接手写专题笔记…"
            />
            <div className="ws-card-head">
              <span className="ws-card-brief">{wikiStatus}</span>
              <button
                type="button"
                className="ws-btn"
                disabled={wikiBusy || !activeWsId}
                onClick={handleSaveWiki}
              >
                保存 Wiki
              </button>
            </div>
          </div>
        )}

        {sideTab === 'artifacts' && (
          <>
            {artifacts.length === 0 ? (
              <p className="ws-card-brief">Agent 执行并发布的报告、ECharts 图表或 CSV 产物将显示在这里。</p>
            ) : (
              artifacts.map((art) => (
                <div key={art.id} className="ws-card">
                  <div className="ws-card-head">
                    <span className="ws-card-title">{art.filename}</span>
                    <span className="ws-badge">{art.kind}</span>
                  </div>
                  <div className="ws-meta-bar">
                    <span>{formatBytes(art.size_bytes)}</span>
                    <button
                      type="button"
                      className="ws-link-btn"
                      onClick={() => handlePreviewArtifact(art)}
                    >
                      在线预览
                    </button>
                    <a
                      className="ws-link-btn"
                      href={workspaceApi.artifactDownloadUrl(activeWsId, art.id)}
                      download
                    >
                      下载文件
                    </a>
                  </div>
                </div>
              ))
            )}
          </>
        )}

        {sideTab === 'memory' && (
          <div className="ws-card">
            <div className="ws-card-head">
              <span className="ws-card-title">跨会话工作区记忆 (memory.md)</span>
              <span className="ws-badge">
                {memoryDraft.length} / {memory?.max_chars ?? 6000}
              </span>
            </div>
            <p className="ws-card-brief">
              透明、人工可控的轻量记忆文件，无需外部向量数据库；每次会话首轮自动随 catalog 注入。
            </p>
            <textarea
              className="ws-memory-editor"
              value={memoryDraft}
              onChange={(e) => setMemoryDraft(e.target.value)}
            />
            <div className="ws-card-head">
              <span className="ws-card-brief">{memoryStatus}</span>
              <button type="button" className="ws-btn primary" onClick={handleSaveMemory}>
                保存记忆
              </button>
            </div>
          </div>
        )}

        {sideTab === 'skills' && (
          <>
            {skills.map((sk) => (
              <div key={sk.name} className="ws-card">
                <div className="ws-card-head">
                  <span className="ws-card-title">{sk.name}</span>
                  <span className="ws-badge skill">
                    {sk.version} · {sk.license}
                  </span>
                </div>
                <div className="ws-card-brief">{sk.description}</div>
                <div className="ws-meta-bar">
                  <span className="ws-badge">建议步数 ≤ {sk.recommended_max_steps}</span>
                  <button
                    type="button"
                    className="ws-link-btn"
                    onClick={() => setPreferredSkill(sk.name)}
                  >
                    设为本次优先 Skill
                  </button>
                </div>
              </div>
            ))}
          </>
        )}
      </div>
    </div>
  );

  return (
    <div className="ws-page">
      <div className="ws-toolbar">
        <div className="ws-toolbar-group">
          <select
            className="ws-select"
            aria-label="选择工作空间"
            value={activeWsId}
            onChange={(e) => {
              setActiveWsId(e.target.value);
              setSelectedResourceIds([]);
              setPreviewFile(null);
            }}
          >
            {workspaces.map((ws) => (
              <option key={ws.id} value={ws.id}>
                {ws.name} ({ws.resource_count})
              </option>
            ))}
          </select>
          <button type="button" className="ws-btn" onClick={handleCreateWorkspace}>
            新建工作空间
          </button>
        </div>

        <div className="ws-toolbar-spacer" />

        <div className="ws-toolbar-group">
          <select
            className="ws-select"
            aria-label="模型路由挡位"
            value={modelTier}
            onChange={(e) => setModelTier(e.target.value as 'auto' | 'fast' | 'strong')}
          >
            <option value="auto">模型：自动分级路由</option>
            <option value="fast">模型：快模型（省 Token）</option>
            <option value="strong">模型：强推理模式</option>
          </select>

          <select
            className="ws-select"
            aria-label="优先 Skill"
            value={preferredSkill}
            onChange={(e) => setPreferredSkill(e.target.value)}
          >
            <option value="">Skill：自动渐进匹配</option>
            {skills.map((sk) => (
              <option key={sk.name} value={sk.name}>
                Skill：{sk.name}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="ws-body">
        <SplitPane
          id="agent-workspace"
          left={leftPane}
          right={rightPane}
          rightOpen
          initialLeftWidth={760}
          minLeftWidth={360}
          ariaLabel="调整对话与资料面板宽度"
        />
      </div>
    </div>
  );
};
