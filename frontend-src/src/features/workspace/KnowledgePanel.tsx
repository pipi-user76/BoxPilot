import { useEffect, useState } from 'react';
import { kbApi, workspaceApi } from '../../api';
import { apiRequest } from '../../api/client';
import type { BoundKbSummary, KnowledgeBaseRecord } from '../../types';

export interface ArchiveTargetItem {
  id: string;
  title: string;
}

export function KnowledgePanel({
  workspaceId,
  artifactId,
  artifactTitle,
  batchArtifacts,
  initialKbId,
  inline,
  onDone,
}: {
  workspaceId: string;
  artifactId?: string;
  artifactTitle?: string;
  batchArtifacts?: ArchiveTargetItem[];
  initialKbId?: string;
  inline?: boolean;
  onDone?: () => void;
}) {
  const [kbs, setKbs] = useState<KnowledgeBaseRecord[]>([]);
  const [bound, setBound] = useState<string[]>([]);
  const [boundSummaries, setBoundSummaries] = useState<BoundKbSummary[]>([]);
  const [defaultKbs, setDefaultKbs] = useState<string[]>([]);
  const [autoArchivePinned, setAutoArchivePinned] = useState(false);
  const [autoArchiveKbId, setAutoArchiveKbId] = useState('');
  const [target, setTarget] = useState('');
  const [savedCount, setSavedCount] = useState<number | null>(null);
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);

  const isBatch = Boolean(batchArtifacts && batchArtifacts.length > 0);
  const isArchive = Boolean(artifactId || isBatch);

  useEffect(() => {
    setSavedCount(null);
    setNotice('');
  }, [artifactId, batchArtifacts?.length]);

  useEffect(() => {
    let active = true;
    void Promise.all([
      kbApi.list(),
      workspaceApi.getKnowledgeBindings(workspaceId),
      isArchive
        ? Promise.resolve({ kb_ids: [] as string[] })
        : kbApi.getDefaults().catch(() => ({ kb_ids: [] as string[] })),
    ])
      .then(([list, binding, defaults]) => {
        if (!active) return;
        const kbList = Array.isArray(list) ? list : [];
        const kbIds = Array.isArray(binding?.kb_ids) ? binding.kb_ids : [];
        const defIds = Array.isArray(defaults?.kb_ids) ? defaults.kb_ids : [];
        setKbs(kbList);
        setBound(kbIds);
        setBoundSummaries(
          Array.isArray(binding?.bound_kb_summaries) ? binding.bound_kb_summaries : [],
        );
        setDefaultKbs(defIds);
        setAutoArchivePinned(Boolean(binding?.auto_archive_pinned));
        setAutoArchiveKbId(binding?.auto_archive_kb_id || kbIds[0] || '');
        if (kbList.length === 1 && !target) {
          setTarget(kbList[0].id);
        }
        if (
          !isArchive &&
          initialKbId &&
          kbList.some((k) => k.id === initialKbId) &&
          !kbIds.includes(initialKbId)
        ) {
          void workspaceApi
            .updateKnowledgeBindings(workspaceId, { kb_ids: [...kbIds, initialKbId] })
            .then((result) => {
              if (active) {
                setBound(result.kb_ids);
                setAutoArchiveKbId(result.auto_archive_kb_id || result.kb_ids[0] || '');
              }
            })
            .catch(() => {
              if (active) setNotice('绑定失败');
            });
        }
      })
      .catch(() => {
        if (active) setNotice('知识库暂不可用');
      });
    return () => {
      active = false;
    };
  }, [workspaceId, initialKbId, isArchive]);

  async function perform(action: () => Promise<void>) {
    setBusy(true);
    setNotice('');
    try {
      await action();
    } catch (e) {
      setNotice(e instanceof Error ? e.message : '操作失败');
    } finally {
      setBusy(false);
    }
  }

  async function archiveTargets() {
    if (!target) return;
    const ids = isBatch ? (batchArtifacts || []).map((a) => a.id) : artifactId ? [artifactId] : [];
    if (!ids.length) return;
    await perform(async () => {
      let okCount = 0;
      const errors: string[] = [];
      const affectedTopics = new Set<string>();
      for (const id of ids) {
        try {
          const proposal = await apiRequest<{ id: string; status: string }>(
            `/workspaces/${workspaceId}/archive-proposals`,
            {
              method: 'POST',
              body: { kb_id: target, artifact_id: id },
            },
          );
          if (proposal.status !== 'committed') {
            const committed = await apiRequest<{ affected_topics?: string[] }>(
              `/archive-proposals/${proposal.id}/commit`,
              { method: 'POST' },
            );
            for (const slug of committed?.affected_topics || []) {
              affectedTopics.add(slug);
            }
          }
          okCount += 1;
        } catch (err) {
          errors.push(err instanceof Error ? err.message : '保存失败');
        }
      }
      setSavedCount(okCount);
      const topicHint =
        affectedTopics.size > 0
          ? ` 专题 ${Array.from(affectedTopics).join('、')} 有新资料待复核更新。`
          : '';
      if (errors.length && okCount === 0) {
        setNotice(errors[0]);
      } else if (errors.length) {
        setNotice(`已保存 ${okCount} 份，${errors.length} 份跳过（${errors[0]}）${topicHint}`);
      } else {
        setNotice(`已成功保存 ${okCount} 份文档到所选知识库，成为独立知识副本。${topicHint}`);
        onDone?.();
      }
    });
  }

  const archiveContent = (
    <div className="kb-archive-box">
      <p className="kb-archive-scope">
        {isBatch
          ? `批量保存本会话全部可归档文档（共 ${batchArtifacts!.length} 份：${batchArtifacts!
              .slice(0, 3)
              .map((a) => a.title)
              .join('、')}${batchArtifacts!.length > 3 ? ' 等' : ''}），仅包含 Markdown 报告与 CSV 表格。`
          : `仅保存当前文档「${artifactTitle || '当前文档'}」到知识库（独立副本，删除会话不受影响）。`}
      </p>
      {kbs.length === 0 ? (
        <p className="kb-bind-empty">暂无可用知识库，请先前往左侧「知识库」页面新建一个知识库。</p>
      ) : (
        <div className="kb-archive-row">
          <select
            aria-label="归档目标知识库"
            value={target}
            disabled={busy}
            onChange={(e) => {
              setTarget(e.target.value);
              setSavedCount(null);
            }}
          >
            <option value="">请选择目标知识库</option>
            {kbs.map((k) => (
              <option key={k.id} value={k.id}>
                {k.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="kb-archive-submit"
            disabled={!target || busy}
            onClick={() => void archiveTargets()}
          >
            {busy ? '保存中…' : savedCount !== null && savedCount > 0 ? '已保存 ✓' : '确认保存到知识库'}
          </button>
        </div>
      )}
      {notice && (
        <p className="kb-archive-done" role="status">
          {notice}
        </p>
      )}
    </div>
  );

  if (inline && isArchive) {
    return archiveContent;
  }

  return (
    <details className="ws-steps-details" open={!isArchive && bound.length > 0}>
      <summary>{isArchive ? '保存到知识库' : `引用知识库（已选 ${bound.length}）`}</summary>
      {!isArchive ? (
        <div className="kb-bind-list">
          <p className="kb-archive-scope">
            勾选后，本会话对话可检索对应知识库内容与专题 Wiki 总纲作为参考。
          </p>
          {kbs.length === 0 ? (
            <p className="kb-bind-empty">暂无知识库</p>
          ) : (
            <>
              {kbs.map((k) => {
                const isDefault = defaultKbs.includes(k.id);
                return (
                  <div key={k.id} className="kb-bind-row">
                    <label className="kb-bind-item">
                      <input
                        type="checkbox"
                        disabled={busy}
                        checked={bound.includes(k.id)}
                        onChange={(e) => {
                          const next = e.target.checked
                            ? [...bound, k.id]
                            : bound.filter((id) => id !== k.id);
                          void perform(async () => {
                            const result = await workspaceApi.updateKnowledgeBindings(workspaceId, {
                              kb_ids: next,
                            });
                            setBound(result.kb_ids);
                            setAutoArchiveKbId(result.auto_archive_kb_id || result.kb_ids[0] || '');
                          });
                        }}
                      />
                      <span>{k.name}</span>
                    </label>
                    <button
                      type="button"
                      className={`kb-default-toggle ${isDefault ? 'is-default' : ''}`}
                      aria-pressed={isDefault}
                      disabled={busy}
                      title={isDefault ? '取消新建会话默认引用' : '设为新建会话默认引用'}
                      onClick={() => {
                        const nextDefaults = isDefault
                          ? defaultKbs.filter((id) => id !== k.id)
                          : [...defaultKbs, k.id];
                        void perform(async () => {
                          const res = await kbApi.setDefaults(nextDefaults);
                          setDefaultKbs(res.kb_ids);
                          setNotice(
                            isDefault
                              ? `已取消「${k.name}」的默认引用`
                              : `已将「${k.name}」设为新建会话默认引用`,
                          );
                        });
                      }}
                    >
                      {isDefault ? '★ 默认' : '设为默认'}
                    </button>
                  </div>
                );
              })}

              <div className="kb-auto-archive-box">
                <label className="kb-bind-item">
                  <input
                    type="checkbox"
                    disabled={busy}
                    checked={autoArchivePinned}
                    onChange={(e) => {
                      const nextEnabled = e.target.checked;
                      const nextTarget = autoArchiveKbId || bound[0] || kbs[0]?.id || '';
                      void perform(async () => {
                        const result = await workspaceApi.updateKnowledgeBindings(workspaceId, {
                          auto_archive_pinned: nextEnabled,
                          auto_archive_kb_id: nextTarget,
                        });
                        setAutoArchivePinned(result.auto_archive_pinned);
                        setAutoArchiveKbId(result.auto_archive_kb_id);
                        setNotice(
                          result.auto_archive_pinned
                            ? '已开启：在成果面板点击 ★ 置顶定稿时将自动归档一份副本到目标知识库。'
                            : '已关闭置顶自动归档。',
                        );
                      });
                    }}
                  />
                  <span>置顶定稿（★）自动同步至知识库</span>
                </label>
                {autoArchivePinned && (
                  <select
                    aria-label="置顶自动归档目标知识库"
                    value={autoArchiveKbId}
                    disabled={busy}
                    onChange={(e) => {
                      const nextTarget = e.target.value;
                      void perform(async () => {
                        const result = await workspaceApi.updateKnowledgeBindings(workspaceId, {
                          auto_archive_pinned: true,
                          auto_archive_kb_id: nextTarget,
                        });
                        setAutoArchiveKbId(result.auto_archive_kb_id);
                      });
                    }}
                  >
                    <option value="">选择目标知识库</option>
                    {kbs.map((k) => (
                      <option key={k.id} value={k.id}>
                        {k.name}
                      </option>
                    ))}
                  </select>
                )}
              </div>
              {boundSummaries.some((s) => s.stale_topic_count > 0) && (
                <p className="kb-stale-topics-hint" style={{ fontSize: '12px', marginTop: '6px' }}>
                  {boundSummaries
                    .filter((s) => s.stale_topic_count > 0)
                    .map((s) => `「${s.name}」有 ${s.stale_topic_count} 个专题待复核更新`)
                    .join('；')}
                  ，可前往知识库页审核增量差异。
                </p>
              )}
            </>
          )}
          {notice && <p className="kb-archive-done" role="status">{notice}</p>}
        </div>
      ) : (
        archiveContent
      )}
    </details>
  );
}
