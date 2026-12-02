import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiRequest } from '../../api/client';
import { MarkdownContent } from '../../components/MarkdownContent';

interface TopicNewSource {
  document_id: string;
  title: string;
}

interface Topic {
  slug: string;
  revision: string;
  content: string;
  stale?: boolean;
  changed_sources?: string[];
  new_sources?: TopicNewSource[];
  needs_update?: boolean;
  updated_at?: string;
}

interface Proposal {
  id: string;
  base_revision: string;
  content: string;
  previous_content: string;
}

export function KnowledgeTopics({
  kbId,
  documentIds,
  allDocumentIds,
}: {
  kbId: string;
  documentIds: string[];
  allDocumentIds?: string[];
}) {
  const navigate = useNavigate();
  const [topics, setTopics] = useState<Topic[]>([]);
  const [slug, setSlug] = useState('overview');
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [draft, setDraft] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);

  const effectiveAllDocs = allDocumentIds && allDocumentIds.length > 0 ? allDocumentIds : documentIds;

  const refresh = useCallback(async () => {
    const list = await apiRequest<Topic[]>(`/kb/${kbId}/topics`);
    if (Array.isArray(list)) {
      setTopics(list);
    }
  }, [kbId]);

  useEffect(() => {
    let active = true;
    void apiRequest<Topic[]>(`/kb/${kbId}/topics`)
      .then((list) => {
        if (active && Array.isArray(list)) {
          setTopics(list);
        }
      })
      .catch(() => {
        // 静默降级，避免未初始化或无权限时打断知识库主界面
      });
    return () => {
      active = false;
    };
  }, [kbId, effectiveAllDocs.length]);

  async function perform(action: () => Promise<void>) {
    setBusy(true);
    setNotice('');
    try {
      await action();
    } catch (e) {
      setNotice(e instanceof Error ? e.message : '专题操作失败');
    } finally {
      setBusy(false);
    }
  }

  const pendingUpdateCount = topics.filter(
    (t) => t.needs_update || t.stale || (t.new_sources?.length || 0) > 0,
  ).length;

  return (
    <details
      className="bp-kb-topic-panel"
      style={{ margin: '8px 16px', padding: 12, border: '1px solid #c7dada', borderRadius: 10 }}
      onToggle={(e) => {
        if (e.currentTarget.open) void perform(refresh);
      }}
    >
      <summary className="bp-kb-topic-summary">
        <span>长期专题 Wiki · 审核、版本与过时检查</span>
        {topics.length > 0 && <span className="bp-kb-topic-count">{topics.length} 篇专题</span>}
        {pendingUpdateCount > 0 && (
          <span className="bp-kb-topic-stale-pill">待更新 {pendingUpdateCount}</span>
        )}
      </summary>
      <p>
        从当前已保存的文档范围生成资料整理草稿；审核发布后，绑定本知识库的工作台会话将自动加载专题 Wiki
        作为先导总纲。
      </p>
      <div className="bp-kb-topic-create-row">
        <label>
          专题标识{' '}
          <input
            aria-label="专题标识"
            value={slug}
            onChange={(e) => setSlug(e.target.value)}
            disabled={busy || !!proposal}
          />
        </label>{' '}
        <button
          type="button"
          className="bp-btn small"
          disabled={busy || !documentIds.length || !!proposal}
          onClick={() =>
            void perform(async () => {
              const next = await apiRequest<Proposal>(`/kb/${kbId}/wiki-proposals`, {
                method: 'POST',
                body: { slug, document_ids: documentIds },
              });
              setProposal(next);
              setDraft(next.content);
            })
          }
        >
          准备更新提案
        </button>
      </div>
      {!proposal && (
        <details style={{ marginTop: 8 }}>
          <summary>手动编写或重建专题</summary>
          <p>移除已失效的旧结论，并使用当前选定文档作为新版本来源。</p>
          <textarea
            aria-label="手动专题内容"
            style={{ width: '100%', minHeight: 120 }}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
          />
          <button
            type="button"
            className="bp-btn small"
            disabled={busy || !draft.trim() || !documentIds.length}
            onClick={() =>
              void perform(async () => {
                const next = await apiRequest<Proposal>(`/kb/${kbId}/wiki-proposals`, {
                  method: 'POST',
                  body: { slug, document_ids: documentIds, content: draft },
                });
                setProposal(next);
              })
            }
          >
            提交为审核草稿
          </button>
        </details>
      )}
      {proposal && (
        <section className="bp-kb-topic-review">
          <h3>审核专题更新</h3>
          <details>
            <summary>原版本</summary>
            <MarkdownContent content={proposal.previous_content || '尚无原版本'} />
          </details>
          <label>
            更新草稿
            <textarea
              aria-label="专题更新草稿"
              style={{ width: '100%', minHeight: 180 }}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />
          </label>
          <details>
            <summary>预览更新</summary>
            <MarkdownContent content={draft} />
          </details>
          <p>请核对新旧资料的分歧、适用范围和引用，审核不等于所有结论已经独立验证。</p>
          <div className="bp-kb-topic-actions">
            <button type="button" className="bp-btn small" disabled={busy} onClick={() => setProposal(null)}>
              取消提案
            </button>
            <button
              type="button"
              className="bp-btn small primary"
              disabled={busy || !draft.trim()}
              onClick={() =>
                void perform(async () => {
                  await apiRequest(`/wiki-proposals/${proposal.id}/apply`, {
                    method: 'POST',
                    body: { content: draft, expected_revision: proposal.base_revision },
                  });
                  setProposal(null);
                  await refresh();
                  setNotice('已发布新版本，历史继续保留。');
                })
              }
            >
              审核并发布
            </button>
          </div>
        </section>
      )}
      {topics.map((topic) => {
        const newCount = topic.new_sources?.length || 0;
        const needsUpdate = Boolean(topic.needs_update || topic.stale || newCount > 0);
        const statusParts: string[] = [];
        if (topic.stale) statusParts.push('来源变更，待复核');
        if (newCount > 0) statusParts.push(`新增 ${newCount} 份未纳入资料`);
        const statusText = statusParts.length > 0 ? statusParts.join(' · ') : '已审核版本';
        return (
          <details key={topic.slug} className="bp-kb-topic-item" style={{ marginTop: 8 }}>
            <summary>
              <strong>{topic.slug}</strong> ·{' '}
              <span className={needsUpdate ? 'bp-kb-topic-status-warn' : ''}>{statusText}</span>
            </summary>
            {newCount > 0 && topic.new_sources && (
              <p className="bp-kb-topic-new-hint">
                新增待融合资料：
                {topic.new_sources
                  .slice(0, 3)
                  .map((s) => `《${s.title}》`)
                  .join('、')}
                {newCount > 3 ? ` 等 ${newCount} 份` : ''}
              </p>
            )}
            <MarkdownContent content={topic.content} />
            <div className="bp-kb-topic-actions">
              {needsUpdate && effectiveAllDocs.length > 0 && (
                <button
                  type="button"
                  className="bp-btn small primary"
                  disabled={busy || !!proposal}
                  onClick={() =>
                    void perform(async () => {
                      const next = await apiRequest<Proposal>(`/kb/${kbId}/wiki-proposals`, {
                        method: 'POST',
                        body: { slug: topic.slug, document_ids: effectiveAllDocs },
                      });
                      setSlug(topic.slug);
                      setProposal(next);
                      setDraft(next.content);
                    })
                  }
                >
                  一键增量更新提案
                </button>
              )}
              <button
                type="button"
                className="bp-btn small"
                disabled={busy}
                onClick={() =>
                  navigate(
                    `/work?knowledge=${encodeURIComponent(kbId)}&topic=${encodeURIComponent(topic.slug)}`,
                  )
                }
              >
                基于此专题深入分析 →
              </button>
              <button
                type="button"
                className="bp-btn small"
                disabled={busy}
                onClick={() =>
                  void perform(async () => {
                    const history = await apiRequest<Topic[]>(
                      `/kb/${kbId}/topics/${encodeURIComponent(topic.slug)}/revisions`,
                    );
                    const prior = history.find((r) => r.revision !== topic.revision);
                    if (!prior) {
                      setNotice('尚无更早版本');
                      return;
                    }
                    const next = await apiRequest<Proposal>(`/kb/${kbId}/wiki-proposals`, {
                      method: 'POST',
                      body: { slug: topic.slug, document_ids: effectiveAllDocs, content: prior.content },
                    });
                    setSlug(topic.slug);
                    setProposal(next);
                    setDraft(next.content);
                  })
                }
              >
                恢复上一版到审核草稿
              </button>
            </div>
          </details>
        );
      })}
      {notice && <p role="status">{notice}</p>}
    </details>
  );
}
