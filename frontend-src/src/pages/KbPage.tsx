import { KnowledgeTopics } from '../features/kb/KnowledgeTopics';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { ApiError, extractErrorMessage, kbApi, triggerUnauthorized } from '../api';
import { SplitPane } from '../components/SplitPane';
import type { KbCitation, KbDocumentSummary, KnowledgeBaseRecord } from '../types';
import { KbChatPane } from '../features/kb/KbChatPane';
import { KbDocsPane } from '../features/kb/KbDocsPane';
import { KbSessionsPane } from '../features/kb/KbSessionsPane';
import {
  buildExportMarkdown,
  normalizeConversation,
  readStoredSelection,
  setsEqual,
  writeStoredSelection,
  type ChatTurn,
  type NormalizedConversation,
} from '../features/kb/kbUtils';
import '../features/users/users.css';
import '../features/kb/kb.css';
import { copyTextToClipboard } from '../utils/browser';

const MAX_PARTIAL_DOC_IDS = 50;

function errorMessage(err: unknown): string {
  if (err instanceof ApiError || err instanceof Error) return err.message;
  return '操作失败，请稍后重试';
}

async function extractFetchErrorMessage(response: Response): Promise<string> {
  try {
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      const payload: unknown = await response.json();
      return extractErrorMessage(payload, response.status).message;
    }
    const text = (await response.text()).trim();
    if (text) return text;
  } catch {
    // Fallback to HTTP status message
  }
  return `提问失败（${response.status}）`;
}

export const KbPage: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();

  const [bases, setBases] = useState<KnowledgeBaseRecord[]>([]);
  const [defaultKbIds, setDefaultKbIds] = useState<string[]>([]);
  const [defaultBusy, setDefaultBusy] = useState(false);
  const [openingWs, setOpeningWs] = useState(false);
  const [linkedWorkspaces, setLinkedWorkspaces] = useState<
    { id: string; name: string; updated_at: string }[]
  >([]);
  const [currentKbId, setCurrentKbId] = useState<string>('');
  const [documents, setDocuments] = useState<KbDocumentSummary[]>([]);
  const [conversations, setConversations] = useState<NormalizedConversation[]>([]);
  const [conversationId, setConversationId] = useState<string>('default');
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [question, setQuestion] = useState('');
  const [useHistory, setUseHistory] = useState(true);
  const [hint, setHint] = useState('');

  // Layout states (dual SplitPane)
  const [chatOpen, setChatOpen] = useState(true);
  const [docsOpen, setDocsOpen] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem('kb.docsOpen') === '1';
    } catch {
      return false;
    }
  });

  // Document multi-select scoping
  const [savedSelection, setSavedSelection] = useState<Set<string>>(() => new Set());
  const [draftSelection, setDraftSelection] = useState<Set<string>>(() => new Set());
  const knownSelectionRef = useRef<Set<string>>(new Set());

  // Streaming, upload & monotonic sequence guards
  const [streaming, setStreaming] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const streamSeqRef = useRef(0);
  const kbLoadSeqRef = useRef(0);
  const convLoadSeqRef = useRef(0);

  // Modals: create, rename, delete KB
  const [createOpen, setCreateOpen] = useState(false);
  const [newKbName, setNewKbName] = useState('');
  const [newKbNote, setNewKbNote] = useState('');
  const [modalError, setModalError] = useState('');
  const [modalBusy, setModalBusy] = useState(false);

  const [renameOpen, setRenameOpen] = useState(false);
  const [renameValue, setRenameValue] = useState('');

  const [deleteOpen, setDeleteOpen] = useState(false);

  const currentKb = useMemo(
    () => bases.find((b) => b.id === currentKbId) || null,
    [bases, currentKbId],
  );

  const abortActiveStream = useCallback(() => {
    streamSeqRef.current += 1;
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    setStreaming(false);
  }, []);

  // Abort active stream on unmount
  useEffect(() => {
    return () => {
      streamSeqRef.current += 1;
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, []);

  const setDocsOpenPersisted = useCallback((next: boolean) => {
    setDocsOpen(next);
    try {
      window.localStorage.setItem('kb.docsOpen', next ? '1' : '0');
    } catch {
      // ignore storage errors
    }
  }, []);

  useEffect(() => {
    if (location.hash === '#docs') {
      setDocsOpenPersisted(true);
    }
  }, [location.hash, setDocsOpenPersisted]);

  // Modal Escape handling (takes priority over closing docsOpen)
  useEffect(() => {
    const anyModalOpen = createOpen || renameOpen || deleteOpen;
    if (!anyModalOpen && !docsOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      if (deleteOpen) {
        setDeleteOpen(false);
        return;
      }
      if (renameOpen) {
        setRenameOpen(false);
        return;
      }
      if (createOpen) {
        setCreateOpen(false);
        return;
      }
      if (docsOpen) {
        setDocsOpenPersisted(false);
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [createOpen, renameOpen, deleteOpen, docsOpen, setDocsOpenPersisted]);

  const loadDocuments = useCallback(async (kbId: string, expectedKbSeq?: number) => {
    const docs = await kbApi.listDocuments(kbId);
    if (expectedKbSeq !== undefined && kbLoadSeqRef.current !== expectedKbSeq) return;
    const list = Array.isArray(docs) ? docs : [];
    setDocuments(list);

    const ids = list.map((d) => d.id);
    const stored = readStoredSelection(kbId);
    let nextSaved: Set<string>;
    let nextKnown: Set<string>;
    if (!stored) {
      nextSaved = new Set(ids);
      nextKnown = new Set(ids);
    } else {
      nextSaved = new Set(Array.from(stored.selected).filter((id) => ids.includes(id)));
      nextKnown = new Set(stored.known);
      for (const id of ids) {
        if (!nextKnown.has(id)) {
          nextSaved.add(id);
        }
      }
      nextKnown = new Set(ids);
    }
    knownSelectionRef.current = nextKnown;
    setSavedSelection(nextSaved);
    setDraftSelection(new Set(nextSaved));
    writeStoredSelection(kbId, nextSaved, nextKnown);
  }, []);

  const loadConversations = useCallback(async (kbId: string, expectedKbSeq?: number) => {
    const rows = await kbApi.listConversations(kbId, 50);
    if (expectedKbSeq !== undefined && kbLoadSeqRef.current !== expectedKbSeq) return;
    const list = Array.isArray(rows) ? rows.map((r) => normalizeConversation(r)) : [];
    setConversations(list);
  }, []);

  const loadHistory = useCallback(
    async (kbId: string, convId: string, expectedKbSeq?: number, expectedConvSeq?: number) => {
      const rows = await kbApi.listMessages(kbId, convId, 50);
      if (expectedKbSeq !== undefined && kbLoadSeqRef.current !== expectedKbSeq) return;
      if (expectedConvSeq !== undefined && convLoadSeqRef.current !== expectedConvSeq) return;
      const list = Array.isArray(rows) ? rows : [];
      const loadedTurns: ChatTurn[] = [];
      for (const row of list.slice().reverse()) {
        loadedTurns.push({
          id: `${row.id}-q`,
          role: 'user',
          text: row.question,
        });
        loadedTurns.push({
          id: `${row.id}-a`,
          role: 'assistant',
          text: row.answer,
          citations: row.citations || [],
          questionForRegen: row.question,
        });
      }
      setTurns(loadedTurns);
    },
    [],
  );

  const loadBases = useCallback(
    async (preferKbId?: string) => {
      setRefreshing(true);
      try {
        const list = await kbApi.list();
        const kbList = Array.isArray(list) ? list : [];
        setBases(kbList);
        if (kbList.length === 0) {
          abortActiveStream();
          setCurrentKbId('');
          setDocuments([]);
          setConversations([]);
          setTurns([]);
          return;
        }
        const targetId =
          (preferKbId && kbList.some((b) => b.id === preferKbId) && preferKbId) ||
          (currentKbId && kbList.some((b) => b.id === currentKbId) && currentKbId) ||
          kbList[0].id;
        setCurrentKbId(targetId);
      } catch (err) {
        setHint(`知识库加载失败：${errorMessage(err)}`);
      } finally {
        setRefreshing(false);
      }
    },
    [abortActiveStream, currentKbId],
  );

  useEffect(() => {
    void loadBases();
    void kbApi
      .getDefaults()
      .then((res) => {
        if (Array.isArray(res?.kb_ids)) setDefaultKbIds(res.kb_ids);
      })
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!currentKbId) return;
    abortActiveStream();
    const kbSeq = ++kbLoadSeqRef.current;
    const convSeq = ++convLoadSeqRef.current;
    setHint('');
    setConversationId('default');
    setTurns([]);
    setLinkedWorkspaces([]);
    void kbApi
      .linkedWorkspaces(currentKbId)
      .then((res) => {
        if (kbLoadSeqRef.current === kbSeq && Array.isArray(res?.workspaces)) {
          setLinkedWorkspaces(res.workspaces);
        }
      })
      .catch(() => {});
    void Promise.all([
      loadDocuments(currentKbId, kbSeq),
      loadConversations(currentKbId, kbSeq),
      loadHistory(currentKbId, 'default', kbSeq, convSeq),
    ]).catch((err) => {
      if (kbLoadSeqRef.current === kbSeq) {
        setHint(errorMessage(err));
      }
    });
  }, [currentKbId, abortActiveStream, loadDocuments, loadConversations, loadHistory]);

  const isSelectionDirty = useMemo(
    () => !setsEqual(draftSelection, savedSelection),
    [draftSelection, savedSelection],
  );

  const allDocumentsSelected = useMemo(
    () => documents.length > 0 && documents.every((doc) => savedSelection.has(doc.id)),
    [documents, savedSelection],
  );

  const scopeLabel = useMemo(() => {
    if (isSelectionDirty) {
      return `待保存：已选 ${draftSelection.size} 篇`;
    }
    if (savedSelection.size === 0) {
      return '检索：未选择文档';
    }
    if (allDocumentsSelected) {
      return '检索：全部文档';
    }
    return `检索：已选 ${savedSelection.size} 篇`;
  }, [isSelectionDirty, draftSelection.size, savedSelection.size, allDocumentsSelected]);

  const handleToggleDoc = (docId: string) => {
    setDraftSelection((prev) => {
      const next = new Set(prev);
      if (next.has(docId)) next.delete(docId);
      else next.add(docId);
      return next;
    });
  };

  const handleSelectAllDocs = (ids: string[]) => {
    setDraftSelection((prev) => {
      const next = new Set(prev);
      for (const id of ids) next.add(id);
      return next;
    });
  };

  const handleClearSelection = () => {
    setDraftSelection(new Set());
  };

  const handleSaveSelection = () => {
    if (!currentKbId) return;
    const next = new Set(draftSelection);
    setSavedSelection(next);
    writeStoredSelection(currentKbId, next, knownSelectionRef.current);
    setHint('检索范围已保存。');
  };

  const handleResetSelection = () => {
    setDraftSelection(new Set(savedSelection));
  };

  const handleSelectConversation = (id: string) => {
    abortActiveStream();
    const kbSeq = kbLoadSeqRef.current;
    const convSeq = ++convLoadSeqRef.current;
    setConversationId(id);
    setChatOpen(true);
    setTurns([]);
    if (currentKbId) {
      void loadHistory(currentKbId, id, kbSeq, convSeq).catch((err) => {
        if (convLoadSeqRef.current === convSeq) {
          setHint(errorMessage(err));
        }
      });
    }
  };

  const handleNewChat = () => {
    abortActiveStream();
    convLoadSeqRef.current += 1;
    const nextId = `chat-${Date.now()}`;
    setConversationId(nextId);
    setTurns([]);
    setChatOpen(true);
    setHint('');
  };

  const handleRenameConversation = async (id: string, title: string) => {
    if (!currentKbId) return;
    try {
      await kbApi.renameConversation(currentKbId, id, title);
      await loadConversations(currentKbId, kbLoadSeqRef.current);
    } catch (err) {
      setHint(errorMessage(err));
    }
  };

  const handleDeleteConversation = async (id: string) => {
    if (!currentKbId) return;
    const kbSeq = kbLoadSeqRef.current;
    try {
      if (conversationId === id) {
        abortActiveStream();
      }
      await kbApi.deleteConversation(currentKbId, id);
      if (conversationId === id) {
        const convSeq = ++convLoadSeqRef.current;
        setConversationId('default');
        await loadHistory(currentKbId, 'default', kbSeq, convSeq);
      }
      await loadConversations(currentKbId, kbSeq);
    } catch (err) {
      setHint(errorMessage(err));
    }
  };

  const handleUploadFile = async (file: File) => {
    if (!currentKbId) return;
    setUploading(true);
    setHint('上传并解析中…');
    try {
      await kbApi.uploadDocument(currentKbId, file);
      await loadDocuments(currentKbId, kbLoadSeqRef.current);
      setHint(`已入库：${file.name}`);
    } catch (err) {
      setHint(`上传失败：${errorMessage(err)}`);
    } finally {
      setUploading(false);
    }
  };

  const handleRefreshDoc = async (docId: string) => {
    if (!currentKbId) return;
    setHint('正在刷新向量…');
    try {
      await kbApi.refreshDocument(currentKbId, docId);
      await loadDocuments(currentKbId, kbLoadSeqRef.current);
      setHint('向量已刷新。');
    } catch (err) {
      setHint(`刷新失败：${errorMessage(err)}`);
    }
  };

  const handleDeleteDoc = async (docId: string) => {
    if (!currentKbId) return;
    try {
      await kbApi.deleteDocument(currentKbId, docId);
      const nextSaved = new Set(savedSelection);
      nextSaved.delete(docId);
      const nextDraft = new Set(draftSelection);
      nextDraft.delete(docId);
      knownSelectionRef.current.delete(docId);
      setSavedSelection(nextSaved);
      setDraftSelection(nextDraft);
      writeStoredSelection(currentKbId, nextSaved, knownSelectionRef.current);
      await loadDocuments(currentKbId, kbLoadSeqRef.current);
      setHint('文档已删除。');
    } catch (err) {
      setHint(`删除失败：${errorMessage(err)}`);
    }
  };

  const handleStop = () => {
    abortRef.current?.abort();
  };

  const handleAsk = async (q: string) => {
    if (!currentKbId) {
      setHint('请先选择或新建知识库');
      return;
    }
    if (savedSelection.size === 0) {
      setHint('请先勾选至少一篇文档并保存范围，再进行提问。');
      setDocsOpenPersisted(true);
      return;
    }
    if (!allDocumentsSelected && savedSelection.size > MAX_PARTIAL_DOC_IDS) {
      setHint(
        `单次局部检索最多选择 ${MAX_PARTIAL_DOC_IDS} 篇文档（当前已选 ${savedSelection.size} 篇），请减少勾选或全选检索全部文档。`,
      );
      setDocsOpenPersisted(true);
      return;
    }

    // Abort any lingering previous stream cleanly before starting a new one
    abortActiveStream();
    const myStreamSeq = ++streamSeqRef.current;
    const targetKbId = currentKbId;
    const targetKbSeq = kbLoadSeqRef.current;

    const userTurnId = `u-${Date.now()}`;
    const assistantTurnId = `a-${Date.now() + 1}`;
    setTurns((prev) => [
      ...prev,
      { id: userTurnId, role: 'user', text: q },
      {
        id: assistantTurnId,
        role: 'assistant',
        text: '',
        statusText: '正在连接知识库…',
        streaming: true,
        questionForRegen: q,
      },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;
    setStreaming(true);
    setHint('');

    let full = '';
    let citations: KbCitation[] = [];

    const isStaleStream = () => streamSeqRef.current !== myStreamSeq;

    const updateAssistant = (patch: Partial<ChatTurn>) => {
      if (isStaleStream()) return;
      setTurns((prev) =>
        prev.map((turn) => (turn.id === assistantTurnId ? { ...turn, ...patch } : turn)),
      );
    };

    try {
      const requestDocIds = allDocumentsSelected ? [] : Array.from(savedSelection);
      const response = await fetch(kbApi.askStreamUrl(targetKbId), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          question: q,
          top_k: 6,
          min_score: 0,
          conversation_id: conversationId,
          use_history: useHistory,
          document_ids: requestDocIds,
        }),
        signal: controller.signal,
      });

      if (!response.ok) {
        const detailMessage = await extractFetchErrorMessage(response);
        if (response.status === 401) {
          triggerUnauthorized();
          const currentPath = `/ui${location.pathname}${location.search}${location.hash}`;
          navigate(`/login.html?next=${encodeURIComponent(currentPath)}`, { replace: true });
        }
        throw new Error(detailMessage);
      }

      if (!response.body) {
        throw new Error(`提问失败（${response.status}）`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        if (isStaleStream()) {
          await reader.cancel().catch(() => {});
          return;
        }
        buffer += decoder.decode(value, { stream: true });
        let cut = buffer.indexOf('\n\n');
        while (cut >= 0) {
          const block = buffer.slice(0, cut);
          buffer = buffer.slice(cut + 2);
          cut = buffer.indexOf('\n\n');
          const eventMatch = block.match(/^event:\s*(.+)$/m);
          const dataMatch = block.match(/^data:\s*(.+)$/m);
          if (!eventMatch || !dataMatch) continue;
          const eventName = eventMatch[1].trim();
          const payload = JSON.parse(dataMatch[1]) as {
            text?: string;
            answer?: string;
            citations?: KbCitation[];
            message?: string;
          };
          if (eventName === 'status' && !full) {
            updateAssistant({ statusText: payload.text || '正在处理…' });
          } else if (eventName === 'citations') {
            citations = payload.citations || [];
            updateAssistant({ citations });
          } else if (eventName === 'delta') {
            full += payload.text || '';
            updateAssistant({ text: full });
          } else if (eventName === 'done') {
            if (Array.isArray(payload.citations)) {
              citations = payload.citations;
            }
            if (!full && typeof payload.answer === 'string') {
              full = payload.answer;
            }
            updateAssistant({ text: full, citations });
          } else if (eventName === 'error') {
            throw new Error(payload.message || '回答失败');
          }
        }
      }

      if (isStaleStream()) return;
      if (!full.trim()) {
        throw new Error('模型没有返回内容');
      }
      updateAssistant({ text: full, citations, streaming: false });
      await loadConversations(targetKbId, targetKbSeq).catch(() => {});
    } catch (err) {
      if (isStaleStream()) return;
      if (err instanceof Error && err.name === 'AbortError') {
        updateAssistant({
          text: full || '已停止。',
          citations,
          streaming: false,
        });
      } else {
        updateAssistant({
          text: `请求失败：${errorMessage(err)}`,
          citations,
          streaming: false,
        });
      }
    } finally {
      if (!isStaleStream()) {
        abortRef.current = null;
        setStreaming(false);
      }
    }
  };

  const handleExportMarkdown = () => {
    if (turns.length === 0) return;
    const kbName = currentKb?.name || '知识库';
    const content = buildExportMarkdown(kbName, turns);
    const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `${kbName}-问答.md`;
    link.click();
    URL.revokeObjectURL(url);
    setHint('已导出 Markdown 问答记录。');
  };

  const handleCopy = (text: string) => {
    void copyTextToClipboard(text).then((ok) => {
      setHint(ok ? '已复制到剪贴板' : '复制失败，请手动选中复制');
    });
  };

  const handleCreateKb = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = newKbName.trim();
    if (!trimmed) {
      setModalError('请输入知识库名称');
      return;
    }
    setModalBusy(true);
    setModalError('');
    try {
      const created = await kbApi.create({ name: trimmed, note: newKbNote.trim() });
      setCreateOpen(false);
      setNewKbName('');
      setNewKbNote('');
      await loadBases(created.id);
    } catch (err) {
      setModalError(errorMessage(err));
    } finally {
      setModalBusy(false);
    }
  };

  const handleRenameKb = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!currentKb) return;
    const trimmed = renameValue.trim();
    if (!trimmed) {
      setModalError('请输入知识库名称');
      return;
    }
    setModalBusy(true);
    setModalError('');
    try {
      await kbApi.rename(currentKb.id, trimmed);
      setRenameOpen(false);
      await loadBases(currentKb.id);
      setHint('知识库已重命名。');
    } catch (err) {
      setModalError(errorMessage(err));
    } finally {
      setModalBusy(false);
    }
  };

  const handleOpenWorkspaceFromKb = async () => {
    if (!currentKbId || openingWs) return;
    setOpeningWs(true);
    try {
      const ws = await kbApi.openWorkspace(currentKbId);
      navigate(`/agent?workspace=${encodeURIComponent(ws.id)}`);
    } catch (err) {
      setHint(errorMessage(err));
    } finally {
      setOpeningWs(false);
    }
  };

  const isCurrentDefault = Boolean(currentKbId && defaultKbIds.includes(currentKbId));

  const handleToggleDefaultKb = async () => {
    if (!currentKbId || defaultBusy) return;
    setDefaultBusy(true);
    try {
      const next = isCurrentDefault
        ? defaultKbIds.filter((id) => id !== currentKbId)
        : [...defaultKbIds, currentKbId];
      const res = await kbApi.setDefaults(next);
      setDefaultKbIds(Array.isArray(res?.kb_ids) ? res.kb_ids : next);
      setHint(
        isCurrentDefault
          ? '已取消该知识库的新建会话默认引用。'
          : '已设为新建会话默认引用知识库。',
      );
    } catch (err) {
      setHint(`默认引用设置失败：${errorMessage(err)}`);
    } finally {
      setDefaultBusy(false);
    }
  };

  const handleDeleteKb = async () => {
    if (!currentKb) return;
    setModalBusy(true);
    setModalError('');
    try {
      abortActiveStream();
      await kbApi.delete(currentKb.id);
      setDeleteOpen(false);
      setCurrentKbId('');
      await loadBases();
      setHint('知识库已删除。');
    } catch (err) {
      setModalError(errorMessage(err));
    } finally {
      setModalBusy(false);
    }
  };

  const innerSplit = (
    <SplitPane
      id="kb-docs"
      initialLeftWidth={640}
      minLeftWidth={300}
      rightOpen={docsOpen}
      ariaLabel="调整问答与文档分栏宽度"
      onCollapseRight={() => setDocsOpenPersisted(false)}
      left={
        <KbChatPane
          currentKb={currentKb}
          turns={turns}
          question={question}
          onQuestionChange={setQuestion}
          useHistory={useHistory}
          onUseHistoryChange={setUseHistory}
          streaming={streaming}
          hint={hint}
          scopeLabel={scopeLabel}
          isSelectionDirty={isSelectionDirty}
          docsOpen={docsOpen}
          onToggleDocs={() => setDocsOpenPersisted(!docsOpen)}
          onOpenDocs={() => setDocsOpenPersisted(true)}
          onBackToSessions={() => setChatOpen(false)}
          onAsk={handleAsk}
          onStop={handleStop}
          onExport={handleExportMarkdown}
          onCopy={handleCopy}
          onUploadFile={handleUploadFile}
          onOpenCreateKb={() => {
            setModalError('');
            setCreateOpen(true);
          }}
        />
      }
      right={
        <KbDocsPane
          documents={documents}
          draftSelection={draftSelection}
          isSelectionDirty={isSelectionDirty}
          uploading={uploading}
          disabled={!currentKb}
          onToggleDoc={handleToggleDoc}
          onSelectAll={handleSelectAllDocs}
          onClearSelection={handleClearSelection}
          onSaveSelection={handleSaveSelection}
          onResetSelection={handleResetSelection}
          onUploadFile={handleUploadFile}
          onAskDoc={(title) => setQuestion(`关于《${title}》，`)}
          onRefreshDoc={handleRefreshDoc}
          onDeleteDoc={handleDeleteDoc}
          onClose={() => setDocsOpenPersisted(false)}
        />
      }
    />
  );

  return (
    <div className="bp-kb-page">
      <header className="bp-kb-header">
        <div className="bp-kb-switcher">
          <select
            className="bp-kb-select"
            aria-label="选择知识库"
            value={currentKbId}
            disabled={bases.length === 0}
            onChange={(e) => setCurrentKbId(e.target.value)}
          >
            {bases.length === 0 ? (
              <option value="">还没有知识库</option>
            ) : (
              bases.map((kb) => (
                <option key={kb.id} value={kb.id}>
                  {kb.name}
                </option>
              ))
            )}
          </select>
          <span className="bp-kb-meta">
            {currentKb
              ? `${documents.length} 篇文档 · ${currentKb.note?.trim() || '跨任务检索'}`
              : '新建一个知识库开始整理资料'}
          </span>
        </div>

        <div className="bp-kb-header-actions">
          <button
            type="button"
            className="bp-btn small"
            disabled={!currentKb || defaultBusy}
            aria-pressed={isCurrentDefault}
            onClick={() => void handleToggleDefaultKb()}
          >
            {isCurrentDefault ? '★ 默认引用中' : '设为默认引用'}
          </button>
          <button
            type="button"
            className="bp-btn small"
            disabled={!currentKb || openingWs}
            onClick={() => void handleOpenWorkspaceFromKb()}
          >
            {openingWs ? '创建中…' : '新建关联会话'}
          </button>
          <button
            type="button"
            className="bp-btn small"
            disabled={!currentKb}
            onClick={() => navigate(`/work?knowledge=${encodeURIComponent(currentKbId)}`)}
          >
            去工作台分析 →
          </button>
          <button
            type="button"
            className="bp-btn small"
            disabled={refreshing}
            onClick={() => void loadBases()}
          >
            {refreshing ? '刷新中…' : '刷新'}
          </button>
          <button
            type="button"
            className="bp-btn small primary"
            onClick={() => {
              setNewKbName('');
              setNewKbNote('');
              setModalError('');
              setCreateOpen(true);
            }}
          >
            新建知识库
          </button>
          <button
            type="button"
            className="bp-btn small"
            disabled={!currentKb}
            onClick={() => {
              if (!currentKb) return;
              setRenameValue(currentKb.name);
              setModalError('');
              setRenameOpen(true);
            }}
          >
            重命名
          </button>
          <button
            type="button"
            className="bp-btn small danger"
            disabled={!currentKb}
            onClick={() => {
              setModalError('');
              setDeleteOpen(true);
            }}
          >
            删除知识库
          </button>
        </div>
      </header>

      {currentKbId && linkedWorkspaces.length > 0 && (
        <div
          className="bp-kb-linked-workspaces"
          style={{
            display: 'flex',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: '6px',
            padding: '6px 16px',
            fontSize: '12px',
            borderBottom: '1px solid var(--border-subtle, #e5e7eb)',
            background: 'var(--bg-subtle, #f8fafc)',
          }}
        >
          <span style={{ color: 'var(--text-muted, #64748b)' }}>已关联工作台会话：</span>
          {linkedWorkspaces.slice(0, 6).map((ws) => (
            <button
              key={ws.id}
              type="button"
              className="bp-btn small"
              onClick={() => navigate(`/agent?workspace=${encodeURIComponent(ws.id)}`)}
            >
              {ws.name} ↗
            </button>
          ))}
        </div>
      )}
      {currentKbId && (
        <KnowledgeTopics
          key={currentKbId}
          kbId={currentKbId}
          documentIds={Array.from(savedSelection)}
          allDocumentIds={documents.map((d) => d.id)}
        />
      )}
      <div className="bp-kb-body">
        <SplitPane
          id="kb-sessions"
          initialLeftWidth={240}
          minLeftWidth={180}
          maxLeftWidth={380}
          rightOpen={chatOpen}
          ariaLabel="调整会话与问答分栏宽度"
          onCollapseRight={() => setChatOpen(false)}
          left={
            <KbSessionsPane
              conversations={conversations}
              activeId={conversationId}
              disabled={!currentKb}
              onSelect={handleSelectConversation}
              onNewChat={handleNewChat}
              onRename={handleRenameConversation}
              onDelete={handleDeleteConversation}
            />
          }
          right={innerSplit}
        />
      </div>

      {createOpen && (
        <div
          className="bp-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="kb-create-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) setCreateOpen(false);
          }}
        >
          <form className="bp-modal" onSubmit={(e) => void handleCreateKb(e)}>
            <div className="bp-modal-head">
              <h3 id="kb-create-title">新建知识库</h3>
              <button
                type="button"
                className="bp-modal-close"
                aria-label="关闭"
                onClick={() => setCreateOpen(false)}
              >
                ×
              </button>
            </div>
            <div className="bp-field">
              <label htmlFor="kb-name-input">名称</label>
              <input
                id="kb-name-input"
                type="text"
                autoFocus
                placeholder="例如：竞品调研资料库"
                value={newKbName}
                onChange={(e) => setNewKbName(e.target.value)}
                required
              />
            </div>
            <div className="bp-field">
              <label htmlFor="kb-note-input">备注（可选）</label>
              <input
                id="kb-note-input"
                type="text"
                placeholder="简要描述知识库用途"
                value={newKbNote}
                onChange={(e) => setNewKbNote(e.target.value)}
              />
            </div>
            {modalError && (
              <p className="bp-modal-error" role="alert">
                {modalError}
              </p>
            )}
            <div className="bp-modal-foot">
              <button type="button" className="bp-btn" onClick={() => setCreateOpen(false)}>
                取消
              </button>
              <button type="submit" className="bp-btn primary" disabled={modalBusy}>
                {modalBusy ? '创建中…' : '创建'}
              </button>
            </div>
          </form>
        </div>
      )}

      {renameOpen && currentKb && (
        <div
          className="bp-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="kb-rename-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) setRenameOpen(false);
          }}
        >
          <form className="bp-modal" onSubmit={(e) => void handleRenameKb(e)}>
            <div className="bp-modal-head">
              <h3 id="kb-rename-title">重命名知识库</h3>
              <button
                type="button"
                className="bp-modal-close"
                aria-label="关闭"
                onClick={() => setRenameOpen(false)}
              >
                ×
              </button>
            </div>
            <div className="bp-field">
              <label htmlFor="kb-rename-input">新名称</label>
              <input
                id="kb-rename-input"
                type="text"
                autoFocus
                value={renameValue}
                onChange={(e) => setRenameValue(e.target.value)}
                required
              />
            </div>
            {modalError && (
              <p className="bp-modal-error" role="alert">
                {modalError}
              </p>
            )}
            <div className="bp-modal-foot">
              <button type="button" className="bp-btn" onClick={() => setRenameOpen(false)}>
                取消
              </button>
              <button type="submit" className="bp-btn primary" disabled={modalBusy}>
                {modalBusy ? '保存中…' : '保存'}
              </button>
            </div>
          </form>
        </div>
      )}

      {deleteOpen && currentKb && (
        <div
          className="bp-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="kb-delete-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) setDeleteOpen(false);
          }}
        >
          <div className="bp-modal">
            <div className="bp-modal-head">
              <h3 id="kb-delete-title">删除「{currentKb.name}」</h3>
              <button
                type="button"
                className="bp-modal-close"
                aria-label="关闭"
                onClick={() => setDeleteOpen(false)}
              >
                ×
              </button>
            </div>
            <p className="bp-modal-note">
              将永久删除该知识库及其中 {documents.length} 篇文档与对话记录，此操作不可撤销。
            </p>
            {modalError && (
              <p className="bp-modal-error" role="alert">
                {modalError}
              </p>
            )}
            <div className="bp-modal-foot">
              <button type="button" className="bp-btn" onClick={() => setDeleteOpen(false)}>
                取消
              </button>
              <button
                type="button"
                className="bp-btn danger-solid"
                disabled={modalBusy}
                onClick={() => void handleDeleteKb()}
              >
                {modalBusy ? '删除中…' : '确认删除'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
