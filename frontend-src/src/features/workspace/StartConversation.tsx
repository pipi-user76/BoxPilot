import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { notifySessionsChanged } from '../../components/ConversationHistory';
import { kbApi, workspaceApi } from '../../api';
import type { KbRecommendation, KnowledgeBaseRecord } from '../../types';
import { TaskCards, type SavedTaskCard } from './TaskCards';
import { generateRequestId } from '../../utils/browser';

export const pendingKey = (id: string) => `boxpilot.pending.${id}`;

export const TEXT_DOC_ACCEPT = '.pdf,.txt,.md,.markdown,.csv,.json,.log';
const TEXT_DOC_EXTS = new Set(['.pdf', '.txt', '.md', '.markdown', '.csv', '.json', '.log']);
const URL_IN_PROMPT_RE = /https?:\/\/[^\s，。！？、；）】》"'`]+/gi;

export function shouldAutoUnbindCard(cardPrompt: string, currentPrompt: string): boolean {
  const base = cardPrompt.trim();
  const curr = currentPrompt.trim();
  if (!base) return false;
  if (!curr) return true;
  if (curr.includes(base)) return false;

  const baseUrls = Array.from(base.matchAll(URL_IN_PROMPT_RE), (m) => m[0].toLowerCase());
  const currUrls = Array.from(curr.matchAll(URL_IN_PROMPT_RE), (m) => m[0].toLowerCase());
  if (baseUrls.length > 0) {
    return !baseUrls.some((u) => currUrls.includes(u));
  }

  const norm = (s: string) => s.toLowerCase().replace(/[\s，。！？、；：（）()【】《》"'`\-_·:.,!?]+/g, '');
  const a = norm(base);
  const b = norm(curr);
  if (b.length < 6 || a.length < 4) return false;
  if (b.includes(a) || a.includes(b)) return false;

  const bigrams = (s: string) => {
    const set = new Set<string>();
    for (let i = 0; i < s.length - 1; i += 1) set.add(s.slice(i, i + 2));
    return set;
  };
  const setA = bigrams(a);
  const setB = bigrams(b);
  if (setA.size === 0) return false;
  let shared = 0;
  for (const bg of setA) {
    if (setB.has(bg)) shared += 1;
  }
  return shared / setA.size < 0.25;
}

export function filterTextFiles(files: File[]): { accepted: File[]; rejected: string[] } {
  const accepted: File[] = [];
  const rejected: string[] = [];
  for (const file of files) {
    const dot = file.name.lastIndexOf('.');
    const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : '';
    if (TEXT_DOC_EXTS.has(ext)) {
      accepted.push(file);
    } else {
      rejected.push(file.name);
    }
  }
  return { accepted, rejected };
}

export function StartConversation() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const initialKbParam = searchParams.get('knowledge') || '';
  const initialTopicParam = searchParams.get('topic') || '';
  const fileInput = useRef<HTMLInputElement>(null);
  const [prompt, setPrompt] = useState(() =>
    initialTopicParam ? `基于知识库专题「${initialTopicParam}」，请进一步分析：` : '',
  );
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [createdId, setCreatedId] = useState('');
  const [card, setCard] = useState<SavedTaskCard | null>(null);
  const [unboundCard, setUnboundCard] = useState<SavedTaskCard | null>(null);
  const [keepBoundOverride, setKeepBoundOverride] = useState(false);
  const [uploaded, setUploaded] = useState<Set<number>>(new Set());
  const [allKbs, setAllKbs] = useState<KnowledgeBaseRecord[]>([]);
  const [selectedKbIds, setSelectedKbIds] = useState<string[]>(() =>
    initialKbParam ? [initialKbParam] : [],
  );
  const [recommendations, setRecommendations] = useState<KbRecommendation[]>([]);

  useEffect(() => {
    let active = true;
    void Promise.all([
      kbApi.list().catch(() => [] as KnowledgeBaseRecord[]),
      kbApi.getDefaults().catch(() => ({ kb_ids: [] as string[] })),
    ]).then(([list, defaults]) => {
      if (!active) return;
      const validList = Array.isArray(list) ? list : [];
      const validDefaults = Array.isArray(defaults?.kb_ids) ? defaults.kb_ids : [];
      setAllKbs(validList);
      const ownedSet = new Set(validList.map((k) => k.id));
      setSelectedKbIds((prev) => {
        const merged = new Set<string>(prev.filter((id) => ownedSet.has(id)));
        for (const id of validDefaults) {
          if (ownedSet.has(id)) merged.add(id);
        }
        if (initialKbParam && ownedSet.has(initialKbParam)) {
          merged.add(initialKbParam);
        }
        return Array.from(merged);
      });
    });
    return () => {
      active = false;
    };
  }, [initialKbParam]);

  useEffect(() => {
    const q = prompt.trim();
    if (q.length < 2 || allKbs.length === 0) {
      setRecommendations([]);
      return;
    }
    let active = true;
    const timer = window.setTimeout(() => {
      void kbApi
        .recommend(q, 3)
        .then((recs) => {
          if (!active) return;
          setRecommendations(Array.isArray(recs) ? recs : []);
        })
        .catch(() => {
          if (active) setRecommendations([]);
        });
    }, 280);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [prompt, allKbs.length]);

  const kbNameMap = useMemo(
    () => new Map(allKbs.map((kb) => [kb.id, kb.name])),
    [allKbs],
  );
  const unselectedRecs = useMemo(
    () => recommendations.filter((r) => !selectedKbIds.includes(r.id)),
    [recommendations, selectedKbIds],
  );

  function appendFiles(incoming: File[]) {
    if (!incoming.length) return;
    const { accepted, rejected } = filterTextFiles(incoming);
    if (accepted.length) {
      setFiles((prev) => [...prev, ...accepted]);
    }
    if (rejected.length) {
      setError(`仅支持 PDF / TXT / MD / CSV / JSON 等文本资料，已忽略：${rejected.join('、')}`);
    } else {
      setError('');
    }
  }

  async function start() {
    if (busy || !prompt.trim()) return;
    setBusy(true);
    setError('');
    try {
      const text = prompt.trim();
      if (text.length > 4000) throw new Error('单条提示词上限 4000 字，长文本请作为资料上传。');
      let workspaceId = createdId;
      if (!workspaceId) {
        const created = await workspaceApi.create(text.split('\n')[0].slice(0, 45), '', text);
        workspaceId = created.id;
        setCreatedId(workspaceId);
        notifySessionsChanged(created);
        // 异步调用 AI 智能命名，不阻塞任务启动；生成完成后自动刷新侧边栏与页头标题
        void workspaceApi
          .autoTitle?.(workspaceId, text)
          ?.then((titled) => {
            if (titled?.id && titled?.name) notifySessionsChanged(titled);
          })
          .catch(() => {});
      }
      if (selectedKbIds.length > 0) {
        await workspaceApi
          .updateKnowledgeBindings(workspaceId, { kb_ids: selectedKbIds })
          .catch(() => {});
      }
      const completed = new Set(uploaded);
      for (const [index, file] of files.entries()) {
        if (completed.has(index)) continue;
        await workspaceApi.uploadResource(workspaceId, file);
        completed.add(index);
        setUploaded(new Set(completed));
      }
      sessionStorage.setItem(
        pendingKey(workspaceId),
        JSON.stringify({ prompt: text, requestId: generateRequestId(), draftId: card?.draft_id }),
      );
      navigate(`/agent?workspace=${encodeURIComponent(workspaceId)}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : '创建会话失败');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="conversation-start">
      <h1>新建会话</h1>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void start();
        }}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          appendFiles(Array.from(e.dataTransfer.files || []));
        }}
      >
        <textarea
          aria-label="任务提示词"
          placeholder="输入任务目标、问题，或点 + 上传文本资料…"
          value={prompt}
          disabled={busy}
          onChange={(e) => {
            const nextVal = e.target.value;
            setPrompt(nextVal);
            if (card && !createdId && !keepBoundOverride && shouldAutoUnbindCard(card.prompt, nextVal)) {
              setUnboundCard(card);
              setCard(null);
            } else if (card && !createdId && !nextVal.trim()) {
              setUnboundCard(card);
              setCard(null);
              setKeepBoundOverride(false);
            }
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
              e.preventDefault();
              void start();
            }
          }}
        />
        {card && (
          <div className="conversation-bound-card">
            <strong>
              {prompt.trim() && prompt.trim() !== card.prompt.trim()
                ? '已绑定任务卡片（发送时先执行卡片配置，再结合新提示词解读）'
                : '任务卡片已保存并同步后端'}
            </strong>
            <button
              type="button"
              disabled={busy || !!createdId}
              onClick={() => {
                setCard(null);
                setUnboundCard(null);
                setKeepBoundOverride(false);
              }}
            >
              {prompt.trim() && prompt.trim() !== card.prompt.trim() ? '解除绑定' : '移除'}
            </button>
          </div>
        )}
        {!card && unboundCard && (
          <div className="conversation-bound-card is-unbound" role="status">
            <span>检测到提示词目标已变更，已自动解除旧任务卡片绑定，将按当前提示词执行。</span>
            <div className="conversation-bound-card-actions">
              <button
                type="button"
                disabled={busy || !!createdId}
                onClick={() => {
                  setCard(unboundCard);
                  setUnboundCard(null);
                  setKeepBoundOverride(true);
                }}
              >
                恢复绑定
              </button>
              <button
                type="button"
                aria-label="忽略提示"
                disabled={busy}
                onClick={() => setUnboundCard(null)}
              >
                ×
              </button>
            </div>
          </div>
        )}
        {files.length > 0 && (
          <div className="conversation-start-files">
            {files.map((file, index) => (
              <span key={`${file.name}-${index}`}>
                {file.name}
                {uploaded.has(index) ? ' ✓' : ''}
                {!uploaded.has(index) && (
                  <button
                    type="button"
                    aria-label={`移除 ${file.name}`}
                    onClick={() => setFiles(files.filter((_, i) => i !== index))}
                  >
                    ×
                  </button>
                )}
              </span>
            ))}
          </div>
        )}
        {(selectedKbIds.length > 0 || unselectedRecs.length > 0) && (
          <div className="conversation-kb-suggest" aria-label="知识库关联">
            {selectedKbIds.length > 0 && (
              <div className="conversation-kb-chips">
                <span className="conversation-kb-label">已关联知识库：</span>
                {selectedKbIds.map((kbId) => (
                  <span key={kbId} className="conversation-kb-chip is-selected">
                    {kbNameMap.get(kbId) || kbId}
                    <button
                      type="button"
                      aria-label={`取消关联知识库 ${kbNameMap.get(kbId) || kbId}`}
                      disabled={busy}
                      onClick={() =>
                        setSelectedKbIds((prev) => prev.filter((id) => id !== kbId))
                      }
                    >
                      ×
                    </button>
                  </span>
                ))}
              </div>
            )}
            {unselectedRecs.length > 0 && (
              <div className="conversation-kb-chips">
                <span className="conversation-kb-label">检测到相关知识库：</span>
                {unselectedRecs.map((rec) => (
                  <button
                    key={rec.id}
                    type="button"
                    className="conversation-kb-rec-btn"
                    title={rec.reason}
                    disabled={busy}
                    onClick={() =>
                      setSelectedKbIds((prev) =>
                        prev.includes(rec.id) ? prev : [...prev, rec.id],
                      )
                    }
                  >
                    + {rec.name}
                    <small>{rec.reason}</small>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        <div className="conversation-start-actions">
          <button
            type="button"
            className="conversation-plus-btn"
            aria-label="上传文本资料"
            title="上传文本资料（PDF / TXT / MD / CSV / JSON）"
            disabled={busy}
            onClick={() => fileInput.current?.click()}
          >
            +
          </button>
          <small>Ctrl / ⌘ + Enter</small>
          <button
            type="submit"
            className="conversation-primary"
            disabled={busy || !prompt.trim()}
          >
            {busy ? '准备中…' : '开始执行 →'}
          </button>
        </div>
        <input
          ref={fileInput}
          type="file"
          hidden
          multiple
          accept={TEXT_DOC_ACCEPT}
          aria-label="添加会话资料"
          onChange={(e) => {
            appendFiles(Array.from(e.target.files || []));
            e.target.value = '';
          }}
        />
        {error && (
          <p className="conversation-error" role="alert">
            {error}
          </p>
        )}
      </form>
      <TaskCards
        disabled={busy || !!createdId}
        onConfigured={(next, selectedFiles) => {
          setCard(next);
          setUnboundCard(null);
          setKeepBoundOverride(false);
          setPrompt((prev) => (prev.trim() ? prev : next.prompt));
          setFiles((prev) => [...new Set([...prev, ...selectedFiles])]);
          setError('');
        }}
      />
    </section>
  );
}
