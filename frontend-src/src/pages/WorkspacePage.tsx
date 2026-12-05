import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { workspaceApi } from '../api';
import type { WorkspaceStreamEvent } from '../api/workspace';
import { notifySessionsChanged, SESSIONS_CHANGED_EVENT } from '../components/ConversationHistory';
import { FloatingPanel } from '../components/FloatingPanel';
import { MarkdownContent } from '../components/MarkdownContent';
import { SplitPane } from '../components/SplitPane';
import { ArtifactOrganizer } from '../features/workspace/ArtifactOrganizer';
import {
  artifactDisplayTitle,
  artifactGroup,
  artifactKindTag,
  ArtifactViewer,
} from '../features/workspace/ArtifactViewer';
import { KnowledgePanel } from '../features/workspace/KnowledgePanel';
import { RunProgress } from '../features/workspace/RunProgress';
import {
  filterTextFiles,
  pendingKey,
  StartConversation,
  TEXT_DOC_ACCEPT,
} from '../features/workspace/StartConversation';
import type {
  AgentArtifactRecord,
  AgentRunRecord,
  WorkspaceRecord,
  WorkspaceResourceRecord,
} from '../types';
import { generateRequestId } from '../utils/browser';
import '../features/workspace/conversation.css';

type Bundle = {
  resources: WorkspaceResourceRecord[];
  runs: AgentRunRecord[];
  artifacts: AgentArtifactRecord[];
};

type Live = {
  prompt: string;
  runId?: string;
  replacingRunId?: string;
  events: WorkspaceStreamEvent[];
  error?: string;
  startedAt: number;
};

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
  const autoOpenedArtifact = useRef(new Set<string>());
  const messagesRef = useRef<HTMLDivElement>(null);

  const [question, setQuestion] = useState('');
  const [error, setError] = useState('');
  const [tab, setTab] = useState<'artifacts' | 'resources'>('artifacts');
  const [rightOpen, setRightOpen] = useState(true);
  const [mobilePane, setMobilePane] = useState<'chat' | 'results'>('chat');
  const [preview, setPreview] = useState<{
    artifact: AgentArtifactRecord;
    content: string;
    truncated?: boolean;
  } | null>(null);
  const [floatingPreview, setFloatingPreview] = useState(false);
  const [batchArchiveOpen, setBatchArchiveOpen] = useState(false);
  const [pinningIds, setPinningIds] = useState<Set<string>>(() => new Set());
  const [pinNotice, setPinNotice] = useState('');
  const [stopping, setStopping] = useState(false);
  const [tier, setTier] = useState<'auto' | 'fast' | 'strong'>('auto');
  const [mode, setMode] = useState<'reply' | 'report'>('report');
  const uploadInput = useRef<HTMLInputElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const lastDraftByWorkspace = useRef(new Map<string, string[] | undefined>());
  const [uploading, setUploading] = useState(false);

  const bundle = bundles[activeId];
  const live = lives[activeId];
  activeRef.current = activeId;

  const refresh = useCallback(async (id: string) => {
    const [resources, runs, artifacts] = await Promise.all([
      workspaceApi.listResources(id),
      workspaceApi.listRuns(id, 'default'),
      workspaceApi.listArtifacts(id),
    ]);
    setBundles((prev) => ({ ...prev, [id]: { resources, runs, artifacts } }));
    return { resources, runs, artifacts };
  }, []);

  useEffect(() => {
    let current = true;
    void workspaceApi
      .list()
      .then((list) => {
        if (!current) return;
        setSessions(list);
        const selected = list.find((s) => s.id === requestedId) || list[0];
        setActiveId(selected?.id || '');
        if (requestedId && !list.some((s) => s.id === requestedId)) {
          setError('会话不存在或无权访问。');
        }
      })
      .catch((e) => {
        if (current) setError(e instanceof Error ? e.message : '会话读取失败');
      });
    return () => {
      current = false;
    };
  }, [requestedId]);

  // 实时同步侧边栏重命名或 AI 自动命名后的会话标题
  useEffect(() => {
    const onSessionsChanged = (event: Event) => {
      const detail = (event as CustomEvent<Partial<WorkspaceRecord> | undefined>).detail;
      if (!detail?.id) return;
      setSessions((prev) =>
        prev.map((item) =>
          item.id === detail.id
            ? {
                ...item,
                ...detail,
                name: detail.name || item.name,
              }
            : item,
        ),
      );
    };
    window.addEventListener(SESSIONS_CHANGED_EVENT, onSessionsChanged);
    return () => window.removeEventListener(SESSIONS_CHANGED_EVENT, onSessionsChanged);
  }, []);

  useEffect(() => {
    setPreview(null);
    setFloatingPreview(false);
    setBatchArchiveOpen(false);
    setQuestion('');
    setError('');
    setMobilePane('chat');
    if (activeId) {
      void refresh(activeId).catch((e) =>
        setError(e instanceof Error ? e.message : '会话读取失败'),
      );
    }
  }, [activeId, refresh]);

  const openArtifact = useCallback(
    async (artifact: AgentArtifactRecord, openRight = true) => {
      const id = activeRef.current;
      if (!id) return;
      try {
        const data = await workspaceApi.artifactContent(id, artifact.id);
        if (activeRef.current === id) {
          setPreview({ artifact, content: data.content, truncated: data.truncated });
          setTab('artifacts');
          if (openRight && !floatingPreview) {
            setRightOpen(true);
            setMobilePane('results');
          }
        }
      } catch (e) {
        if (activeRef.current === id) {
          setError(e instanceof Error ? e.message : '产物读取失败');
        }
      }
    },
    [floatingPreview],
  );

  const send = useCallback(
    async (
      id: string,
      prompt: string,
      requestId: string,
      draftIdsInput?: string | string[],
      replaceRunId?: string,
    ) => {
      if (!prompt.trim() || controllers.current.has(id)) return;
      const normalizedDraftIds = Array.isArray(draftIdsInput)
        ? draftIdsInput.filter(Boolean)
        : draftIdsInput
          ? [draftIdsInput]
          : [];
      if (draftIdsInput !== undefined) {
        lastDraftByWorkspace.current.set(
          id,
          normalizedDraftIds.length > 0 ? normalizedDraftIds : undefined,
        );
      }
      const controller = new AbortController();
      controllers.current.set(id, controller);
      setLives((prev) => ({
        ...prev,
        [id]: {
          prompt,
          runId: replaceRunId,
          replacingRunId: replaceRunId,
          events: [],
          startedAt: Date.now(),
        },
      }));
      if (replaceRunId) {
        setBundles((prev) => {
          const current = prev[id];
          if (!current) return prev;
          return {
            ...prev,
            [id]: {
              ...current,
              artifacts: current.artifacts.filter((a) => a.run_id !== replaceRunId),
            },
          };
        });
        setPreview((prev) => {
          if (prev && prev.artifact.run_id === replaceRunId) {
            setFloatingPreview(false);
            return null;
          }
          return prev;
        });
      }
      if (activeRef.current === id) {
        if (!replaceRunId) setQuestion('');
        setError('');
      }
      const existing = sessions.find((s) => s.id === id);
      notifySessionsChanged({
        id,
        name: existing?.name || prompt.split('\n')[0].slice(0, 45),
      });

      try {
        await workspaceApi.streamRun(
          id,
          {
            question: prompt,
            conversation_id: 'default',
            model_tier: tier,
            delivery_mode: mode,
            request_id: requestId,
            ...(normalizedDraftIds.length === 1 ? { draft_id: normalizedDraftIds[0] } : {}),
            ...(normalizedDraftIds.length > 0 ? { draft_ids: normalizedDraftIds } : {}),
            ...(replaceRunId ? { replace_run_id: replaceRunId } : {}),
          },
          (event) => {
            if (event.event === 'run_started') {
              sessionStorage.removeItem(pendingKey(id));
              setLives((prev) => ({
                ...prev,
                [id]: { ...prev[id], runId: String(event.data.run_id) },
              }));
            } else if (
              [
                'skill_activated',
                'tool_call',
                'tool_result',
                'execution_progress',
                'graph_node',
                'budget_wrapup',
              ].includes(event.event)
            ) {
              setLives((prev) => ({
                ...prev,
                [id]: { ...prev[id], events: [...(prev[id]?.events || []), event] },
              }));
            } else if (event.event === 'error') {
              const msg = String(event.data.message || '执行失败');
              setLives((prev) => ({ ...prev, [id]: { ...prev[id], error: msg } }));
              if (activeRef.current === id) setError(msg);
            }
          },
          controller.signal,
        );
      } catch (e) {
        if ((e as Error).name !== 'AbortError' && activeRef.current === id) {
          setError(e instanceof Error ? e.message : '连接中断');
          if (!replaceRunId) setQuestion(prompt);
        }
      } finally {
        const isCurrent = controllers.current.get(id) === controller;
        if (isCurrent) {
          controllers.current.delete(id);
          setLives((prev) => {
            const next = { ...prev };
            delete next[id];
            return next;
          });
        }
        if (isCurrent || !controller.signal.aborted) {
          try {
            const fresh = await refresh(id);
            notifySessionsChanged({ id });
            if (activeRef.current === id && fresh.artifacts.length > 0) {
              const scoped = replaceRunId
                ? fresh.artifacts.filter((a) => a.run_id === replaceRunId)
                : fresh.artifacts;
              const candidates = scoped.length > 0 ? scoped : fresh.artifacts;
              const primary =
                candidates.find((a) => a.filename.toLowerCase() === 'summary.json') ||
                candidates.find((a) => artifactGroup(a) === 'report') ||
                candidates[0];
              if (primary && !autoOpenedArtifact.current.has(primary.id)) {
                autoOpenedArtifact.current.add(primary.id);
                void openArtifact(primary, true);
              }
            }
          } catch {
            if (activeRef.current === id) setError('执行记录读取失败');
          }
        }
      }
    },
    [tier, mode, refresh, sessions, openArtifact],
  );

  const continueRun = useCallback(
    async (run: AgentRunRecord) => {
      if (!activeId || controllers.current.has(activeId)) return;
      const id = activeId;
      let hasCheckpoint = false;
      try {
        const cp = await workspaceApi.getRunCheckpoint?.(id, run.id);
        hasCheckpoint = Boolean(cp?.available);
      } catch {
        hasCheckpoint = false;
      }
      if (!hasCheckpoint) {
        void send(
          id,
          run.question,
          generateRequestId(),
          lastDraftByWorkspace.current.get(id),
          run.id,
        );
        return;
      }
      const controller = new AbortController();
      controllers.current.set(id, controller);
      setLives((prev) => ({
        ...prev,
        [id]: {
          prompt: run.question,
          runId: run.id,
          replacingRunId: run.id,
          events: [
            {
              event: 'execution_progress',
              data: { message: '已检测到 LangGraph 执行断点，正在从上次中断节点恢复…' },
            },
          ],
          startedAt: Date.now(),
        },
      }));
      if (activeRef.current === id) setError('');
      try {
        await workspaceApi.resumeRun(id, run.id, tier, controller.signal);
      } catch (e) {
        if ((e as Error).name !== 'AbortError' && activeRef.current === id) {
          setError(e instanceof Error ? e.message : '断点恢复失败');
        }
      } finally {
        const isCurrent = controllers.current.get(id) === controller;
        if (isCurrent) {
          controllers.current.delete(id);
          setLives((prev) => {
            const next = { ...prev };
            delete next[id];
            return next;
          });
        }
        if (isCurrent || !controller.signal.aborted) {
          try {
            const fresh = await refresh(id);
            notifySessionsChanged({ id });
            if (activeRef.current === id && fresh.artifacts.length > 0) {
              const scoped = fresh.artifacts.filter((a) => a.run_id === run.id);
              const candidates = scoped.length > 0 ? scoped : fresh.artifacts;
              const primary =
                candidates.find((a) => a.filename.toLowerCase() === 'summary.json') ||
                candidates.find((a) => artifactGroup(a) === 'report') ||
                candidates[0];
              if (primary && !autoOpenedArtifact.current.has(primary.id)) {
                autoOpenedArtifact.current.add(primary.id);
                void openArtifact(primary, true);
              }
            }
          } catch {
            if (activeRef.current === id) setError('执行记录读取失败');
          }
        }
      }
    },
    [activeId, tier, send, refresh, openArtifact],
  );

  useEffect(() => {
    if (!activeId || !bundle || started.current.has(activeId)) return;
    const pending = sessionStorage.getItem(pendingKey(activeId));
    if (!pending) return;
    try {
      const data = JSON.parse(pending) as {
        prompt: string;
        requestId: string;
        draftId?: string;
        draftIds?: string[];
      };
      if (!data.prompt || !data.requestId) throw new Error('invalid');
      started.current.add(activeId);
      const pendingDrafts =
        Array.isArray(data.draftIds) && data.draftIds.length > 0
          ? data.draftIds
          : data.draftId;
      void send(activeId, data.prompt, data.requestId, pendingDrafts);
    } catch {
      setError('初始任务读取失败，请重新发送。');
    }
  }, [activeId, bundle, send]);

  useEffect(() => {
    if (
      !activeId ||
      !bundle?.runs.some((r) => r.status === 'running' || r.status === 'queued') ||
      live
    ) {
      return;
    }
    const timer = window.setInterval(() => {
      void refresh(activeId).catch(() => {});
    }, 2000);
    return () => window.clearInterval(timer);
  }, [activeId, bundle, live, refresh]);

  // 在底部时自动跟随滚动
  useEffect(() => {
    const el = messagesRef.current;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 96;
    if (nearBottom) {
      el.scrollTop = el.scrollHeight;
    }
  }, [bundle?.runs.length, live?.events.length]);

  async function upload(files: File[]) {
    if (!activeId || uploading || files.length === 0) return;
    const { accepted, rejected } = filterTextFiles(files);
    if (rejected.length) {
      setError(`仅支持 PDF / TXT / MD / CSV / JSON 等文本资料，已忽略：${rejected.join('、')}`);
    } else {
      setError('');
    }
    if (!accepted.length) return;
    const id = activeId;
    setUploading(true);
    try {
      for (const file of accepted) await workspaceApi.uploadResource(id, file);
      await refresh(id);
    } catch (e) {
      setError(e instanceof Error ? e.message : '上传失败');
    } finally {
      setUploading(false);
    }
  }

  const togglePinArtifact = useCallback(async (artifact: AgentArtifactRecord) => {
    const id = activeRef.current;
    if (!id) return;
    const nextPinned = !artifact.pinned;
    setPinningIds((prev) => new Set(prev).add(artifact.id));
    setBundles((prev) => {
      const current = prev[id];
      if (!current) return prev;
      return {
        ...prev,
        [id]: {
          ...current,
          artifacts: current.artifacts.map((item) =>
            item.id === artifact.id ? { ...item, pinned: nextPinned } : item,
          ),
        },
      };
    });
    setPreview((prev) =>
      prev && prev.artifact.id === artifact.id
        ? { ...prev, artifact: { ...prev.artifact, pinned: nextPinned } }
        : prev,
    );
    try {
      const updated = await workspaceApi.setArtifactPinned(id, artifact.id, nextPinned);
      if (activeRef.current === id) {
        setBundles((prev) => {
          const current = prev[id];
          if (!current) return prev;
          return {
            ...prev,
            [id]: {
              ...current,
              artifacts: current.artifacts.map((item) =>
                item.id === updated.id ? { ...item, pinned: updated.pinned } : item,
              ),
            },
          };
        });
        setPreview((prev) =>
          prev && prev.artifact.id === updated.id
            ? { ...prev, artifact: { ...prev.artifact, pinned: updated.pinned } }
            : prev,
        );
        if (updated.auto_archive_notice) {
          setPinNotice(updated.auto_archive_notice);
        } else {
          setPinNotice('');
        }
      }
    } catch (e) {
      // 回滚本地乐观状态
      setBundles((prev) => {
        const current = prev[id];
        if (!current) return prev;
        return {
          ...prev,
          [id]: {
            ...current,
            artifacts: current.artifacts.map((item) =>
              item.id === artifact.id ? { ...item, pinned: !nextPinned } : item,
            ),
          },
        };
      });
      setPreview((prev) =>
        prev && prev.artifact.id === artifact.id
          ? { ...prev, artifact: { ...prev.artifact, pinned: !nextPinned } }
          : prev,
      );
      if (activeRef.current === id) {
        setError(e instanceof Error ? e.message : '更新产物置顶状态失败');
      }
    } finally {
      setPinningIds((prev) => {
        const next = new Set(prev);
        next.delete(artifact.id);
        return next;
      });
    }
  }, []);

  const sortedRuns = useMemo(
    () => [...(bundle?.runs || [])].sort((a, b) => a.created_at.localeCompare(b.created_at)),
    [bundle?.runs],
  );

  const archivableArtifacts = useMemo(
    () =>
      (bundle?.artifacts || [])
        .filter((a) => ['markdown', 'csv'].includes(a.kind))
        .map((a) => ({ id: a.id, title: artifactDisplayTitle(a) })),
    [bundle?.artifacts],
  );

  const artifactCount = bundle?.artifacts.length || 0;
  const resourceCount = bundle?.resources.length || 0;
  const session = sessions.find((s) => s.id === activeId);
  const runningRun = bundle?.runs.find((r) => r.status === 'running' || r.status === 'queued');
  const waiting = Boolean(live || runningRun);

  async function stopExecution() {
    if (!activeId || stopping) return;
    setStopping(true);
    const id = activeId;
    const targetRunId = live?.runId || runningRun?.id;
    try {
      if (targetRunId) {
        await workspaceApi.cancelRun(id, targetRunId).catch(() => {});
      }
      controllers.current.get(id)?.abort();
      controllers.current.delete(id);
      setLives((prev) => {
        if (!prev[id]) return prev;
        const next = { ...prev };
        delete next[id];
        return next;
      });
      const fresh = await refresh(id).catch(() => null);
      if (!targetRunId && fresh) {
        const activeRun = fresh.runs.find((r) => r.status === 'running' || r.status === 'queued');
        if (activeRun) {
          await workspaceApi.cancelRun(id, activeRun.id).catch(() => {});
          await refresh(id).catch(() => {});
        }
      }
    } finally {
      setStopping(false);
    }
  }

  const chat = (
    <div
      className="conversation-thread"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        void upload(Array.from(e.dataTransfer.files));
      }}
    >
      <div className="conversation-messages" ref={messagesRef} aria-live="polite">
        {sortedRuns.length === 0 && !live && (
          <div className="conversation-empty">
            <p>输入任务或拖入资料开始执行。</p>
          </div>
        )}
        {sortedRuns.map((run) =>
          live && (live.runId === run.id || live.replacingRunId === run.id) ? (
            <article key={run.id} className="conversation-turn">
              <div className="conversation-user">{live.prompt}</div>
              <RunProgress events={live.events} running startedAt={live.startedAt} />
            </article>
          ) : (
            <article key={run.id} className="conversation-turn">
              <div className="conversation-user">{run.question}</div>
              <div className="conversation-answer">
                <div className="conversation-speaker-row">
                  <span className="conversation-speaker">BoxPilot</span>
                  {run.status === 'cancelled' && (
                    <span className="conversation-stopped-tag">已停止</span>
                  )}
                </div>
                {run.answer ? (
                  <MarkdownContent content={run.answer} />
                ) : (
                  <p>
                    {['queued', 'running'].includes(run.status)
                      ? '执行中…'
                      : run.error_message || '无回答输出。'}
                  </p>
                )}
                {run.error_message && run.answer && <p role="alert">{run.error_message}</p>}
                {run.delivery?.status === 'partial' && (
                  <p className="conversation-notice">
                    缺项：{run.delivery.missing?.join('、') || '部分证据待复核'}
                  </p>
                )}
                {run.artifacts.length > 0 && (
                  <div className="conversation-result-links">
                    {run.artifacts.map((art) => (
                      <button key={art.id} type="button" onClick={() => void openArtifact(art)}>
                        {artifactKindTag(art)} · {artifactDisplayTitle(art)}
                      </button>
                    ))}
                  </div>
                )}
                <RunProgress
                  events={
                    run.events?.map((event) => ({
                      event: event.event_type,
                      data: event.payload,
                    })) || []
                  }
                  running={['running', 'queued'].includes(run.status)}
                  startedAt={Date.parse(run.created_at)}
                />
                {!['running', 'queued'].includes(run.status) && (
                  <div className="conversation-turn-actions">
                    {run.status === 'cancelled' ||
                    (run.status === 'failed' && run.error_code === 'SERVICE_RESTARTED_RESUMABLE') ? (
                      <button
                        type="button"
                        className="conversation-continue-btn"
                        disabled={waiting}
                        onClick={() => void continueRun(run)}
                      >
                        ▶ 继续执行
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={waiting}
                        onClick={() =>
                          void send(activeId, run.question, generateRequestId(), undefined, run.id)
                        }
                      >
                        ↻ 重新生成
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={waiting}
                      onClick={() => {
                        setQuestion(run.question);
                        composerRef.current?.focus();
                      }}
                    >
                      编辑后重试
                    </button>
                  </div>
                )}
                {(run.evidences.length > 0 || run.steps_used > 0) && (
                  <details className="conversation-meta-details">
                    <summary>
                      证据与元数据（{run.steps_used} 步 · {run.evidences.length} 条证据）
                    </summary>
                    <p>{run.model_used}</p>
                    {run.evidences.map((ev) => (
                      <p key={ev.evidence_id}>
                        {ev.filename} · {ev.locator}
                      </p>
                    ))}
                  </details>
                )}
              </div>
            </article>
          ),
        )}
        {live && !sortedRuns.some((r) => r.id === live.runId || r.id === live.replacingRunId) && (
          <article className="conversation-turn">
            <div className="conversation-user">{live.prompt}</div>
            <RunProgress events={live.events} running startedAt={live.startedAt} />
          </article>
        )}
      </div>

      <form
        className="conversation-composer"
        onSubmit={(e) => {
          e.preventDefault();
          if (activeId && question.trim()) {
            void send(activeId, question.trim(), generateRequestId());
          }
        }}
      >
        {error && (
          <p role="alert" className="conversation-error">
            {error}
          </p>
        )}
        <textarea
          ref={composerRef}
          aria-label="会话任务或追问"
          value={question}
          maxLength={4000}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="输入任务或追问…"
          disabled={uploading}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              if (question.trim() && !waiting) {
                void send(activeId, question.trim(), generateRequestId());
              }
            }
          }}
        />
        <div className="conversation-composer-bar">
          <button
            type="button"
            className="conversation-plus-btn"
            aria-label="上传文本资料"
            title="上传文本资料（PDF / TXT / MD / CSV / JSON）"
            disabled={uploading}
            onClick={() => uploadInput.current?.click()}
          >
            {uploading ? '…' : '+'}
          </button>
          <span>{resourceCount} 份资料</span>
          {waiting ? (
            <button
              type="button"
              className="conversation-stop-btn"
              aria-label="停止运行"
              title="停止运行"
              disabled={stopping}
              onClick={() => void stopExecution()}
            >
              <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
                <rect x="6" y="6" width="12" height="12" rx="2.5" fill="currentColor" />
              </svg>
              <span>{stopping ? '停止中…' : '停止'}</span>
            </button>
          ) : (
            <button
              type="submit"
              className="conversation-primary"
              disabled={!question.trim() || uploading}
            >
              发送 ↑
            </button>
          )}
        </div>
        <input
          type="file"
          hidden
          multiple
          accept={TEXT_DOC_ACCEPT}
          ref={uploadInput}
          aria-label="上传会话资料"
          onChange={(e) => {
            void upload(Array.from(e.target.files || []));
            e.target.value = '';
          }}
        />
      </form>
    </div>
  );

  const results = (
    <aside className="conversation-results">
      <nav>
        <button
          type="button"
          className={tab === 'artifacts' ? 'active' : ''}
          onClick={() => setTab('artifacts')}
        >
          成果 {artifactCount}
        </button>
        <button
          type="button"
          className={tab === 'resources' ? 'active' : ''}
          onClick={() => setTab('resources')}
        >
          资料 {resourceCount}
        </button>
        <button
          type="button"
          className="conversation-results-hide"
          title="收起面板"
          aria-label="收起成果面板"
          onClick={() => {
            setRightOpen(false);
            setMobilePane('chat');
          }}
        >
          →
        </button>
      </nav>
      <div className="conversation-results-scroll">
        {preview && !floatingPreview && (
          <ArtifactViewer
            workspaceId={activeId}
            artifact={preview.artifact}
            content={preview.content}
            truncated={preview.truncated}
            floating={false}
            onToggleFloating={() => setFloatingPreview(true)}
            onTogglePin={(art) => void togglePinArtifact(art)}
            onClose={() => setPreview(null)}
          />
        )}
        {tab === 'artifacts' ? (
          artifactCount > 0 ? (
            <div className="artifact-groups">
              {pinNotice && (
                <p className="conversation-notice" role="status">
                  {pinNotice}
                </p>
              )}
              {archivableArtifacts.length > 0 && (
                <div className="artifact-batch-kb">
                  <button
                    type="button"
                    className={`artifact-kb-btn ${batchArchiveOpen ? 'is-active' : ''}`}
                    onClick={() => setBatchArchiveOpen((v) => !v)}
                  >
                    批量存至知识库（{archivableArtifacts.length} 份文档）
                  </button>
                  {batchArchiveOpen && (
                    <div className="artifact-kb-drawer">
                      <KnowledgePanel
                        workspaceId={activeId}
                        batchArtifacts={archivableArtifacts}
                        inline
                      />
                    </div>
                  )}
                </div>
              )}
              <ArtifactOrganizer
                artifacts={bundle?.artifacts || []}
                runs={sortedRuns}
                selectedArtifactId={preview?.artifact.id}
                pinningIds={pinningIds}
                onSelect={(art) => void openArtifact(art)}
                onTogglePin={(art) => void togglePinArtifact(art)}
              />
            </div>
          ) : (
            <div className="conversation-results-empty">暂无成果</div>
          )
        ) : (
          <div className="conversation-resource-list">
            <p className="conversation-resource-hint">
              此处存放供当前会话分析的参考输入（上传文件、任务快照与勾选引用的知识库），与左侧生成成果分开管理。
            </p>
            {activeId && (
              <KnowledgePanel
                key={activeId}
                workspaceId={activeId}
                initialKbId={params.get('knowledge') || undefined}
              />
            )}
            <h4 className="conversation-resource-heading">会话输入文件（{resourceCount}）</h4>
            {bundle?.resources.length ? (
              bundle.resources.map((resource) => (
                <div className="conversation-resource" key={resource.id}>
                  <strong>{resource.title}</strong>
                  {resource.brief && <p>{resource.brief}</p>}
                </div>
              ))
            ) : (
              <p className="kb-bind-empty">暂未上传文件，可点击下方按钮或拖入对话区补充资料。</p>
            )}
            <button type="button" onClick={() => uploadInput.current?.click()}>
              + 补充上传资料
            </button>
          </div>
        )}
      </div>
    </aside>
  );

  return (
    <div className="conversation-app">
      <main className="conversation-main">
        {activeId ? (
          <>
            <header className="conversation-header">
              <strong className="conversation-title">{session?.name || '云端工作台'}</strong>
              <div className="conversation-header-actions">
                <div className="conversation-mobile-tabs" role="tablist" aria-label="切换视图">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={mobilePane === 'chat'}
                    className={mobilePane === 'chat' ? 'active' : ''}
                    onClick={() => setMobilePane('chat')}
                  >
                    对话
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={mobilePane === 'results'}
                    className={mobilePane === 'results' ? 'active' : ''}
                    onClick={() => {
                      setRightOpen(true);
                      setMobilePane('results');
                    }}
                  >
                    成果 {artifactCount}
                  </button>
                </div>
                <button
                  type="button"
                  className="conversation-pane-toggle"
                  onClick={() => setRightOpen((prev) => !prev)}
                >
                  {rightOpen ? '收起成果' : `展开成果 (${artifactCount})`}
                </button>
                <details className="conversation-settings">
                  <summary>设置</summary>
                  <div className="conversation-settings-menu">
                    <label>
                      交付
                      <select
                        aria-label="交付方式"
                        value={mode}
                        onChange={(e) => setMode(e.target.value as 'reply' | 'report')}
                      >
                        <option value="report">报告与成果</option>
                        <option value="reply">简洁回答</option>
                      </select>
                    </label>
                    <label>
                      模型
                      <select
                        aria-label="模型路由挡位"
                        value={tier}
                        onChange={(e) => setTier(e.target.value as typeof tier)}
                      >
                        <option value="auto">自动</option>
                        <option value="fast">快速</option>
                        <option value="strong">深入</option>
                      </select>
                    </label>
                  </div>
                </details>
              </div>
            </header>
            <div
              className={`conversation-work-area ${mobilePane === 'results' ? 'is-mobile-results' : 'is-mobile-chat'}`}
            >
              <SplitPane
                id="conversation-results"
                left={chat}
                right={results}
                rightOpen={rightOpen}
                onCollapseRight={() => setRightOpen(false)}
                initialLeftWidth={680}
                minLeftWidth={320}
                ariaLabel="调整对话与成果区域"
              />
            </div>
            {preview && floatingPreview && (
              <FloatingPanel
                title={`${artifactDisplayTitle(preview.artifact)} · ${preview.artifact.filename}`}
                onClose={() => setFloatingPreview(false)}
              >
                <ArtifactViewer
                  workspaceId={activeId}
                  artifact={preview.artifact}
                  content={preview.content}
                  truncated={preview.truncated}
                  floating
                  onTogglePin={(art) => void togglePinArtifact(art)}
                  onToggleFloating={() => {
                    setFloatingPreview(false);
                    setRightOpen(true);
                  }}
                  onClose={() => {
                    setFloatingPreview(false);
                    setPreview(null);
                  }}
                />
              </FloatingPanel>
            )}
          </>
        ) : (
          <div className="conversation-landing">
            <StartConversation />
            {error && <p role="alert">{error}</p>}
          </div>
        )}
      </main>
    </div>
  );
}
