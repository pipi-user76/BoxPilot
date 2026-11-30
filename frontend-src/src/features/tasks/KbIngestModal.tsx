import React, { useEffect, useState } from 'react';
import { kbApi } from '../../api';
import type { KnowledgeBaseRecord, TaskKbDocument } from '../../types';

export function useTaskKbStatus(taskId: string | null) {
  const [docs, setDocs] = useState<TaskKbDocument[]>([]);
  const [refreshTick, setRefreshTick] = useState(0);

  useEffect(() => {
    if (!taskId) {
      setDocs([]);
      return;
    }
    let cancelled = false;
    kbApi
      .listTaskDocuments(taskId)
      .then((rows) => {
        if (!cancelled) setDocs(Array.isArray(rows) ? rows : []);
      })
      .catch(() => {
        if (!cancelled) setDocs([]);
      });
    return () => {
      cancelled = true;
    };
  }, [taskId, refreshTick]);

  return {
    kbDocs: docs,
    isIngested: docs.length > 0,
    refreshKbStatus: () => setRefreshTick((v) => v + 1),
  };
}

export interface KbIngestModalProps {
  open: boolean;
  taskId: string | null;
  onClose: () => void;
  onIngested: () => void;
}

export const KbIngestModal: React.FC<KbIngestModalProps> = ({
  open,
  taskId,
  onClose,
  onIngested,
}) => {
  const [bases, setBases] = useState<KnowledgeBaseRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedKb, setSelectedKb] = useState('');
  const [newName, setNewName] = useState('');
  const [includeChat, setIncludeChat] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setIncludeChat(true);
    setNewName('');
    kbApi
      .list()
      .then((list) => {
        if (cancelled) return;
        const rows = Array.isArray(list) ? list : [];
        setBases(rows);
        setSelectedKb(rows.length > 0 ? rows[0].id : '__new__');
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : '加载知识库列表失败');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        onClose();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  if (!open || !taskId) return null;

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      let kbId = selectedKb;
      if (!kbId) throw new Error('请先选择一个知识库');
      if (kbId === '__new__') {
        const trimmed = newName.trim();
        if (!trimmed) throw new Error('请给新知识库起个名字');
        const created = await kbApi.create({ name: trimmed, note: '' });
        kbId = created.id;
      }
      await kbApi.ingestTask(kbId, { task_id: taskId, include_chat: includeChat });
      onIngested();
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '入库失败');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="tp-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="添加到知识库"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <form className="tp-modal" onSubmit={(e) => void handleSubmit(e)}>
        <header className="tp-modal-head">
          <div>
            <p className="tp-detail-eyebrow">添加到知识库</p>
            <h2>选择目标知识库</h2>
          </div>
          <button type="button" className="tp-icon-btn" aria-label="关闭" onClick={onClose}>
            ×
          </button>
        </header>
        <div className="tp-modal-body">
          <label className="tp-field">
            <span className="tp-field-label">知识库</span>
            <select
              value={selectedKb}
              onChange={(e) => setSelectedKb(e.target.value)}
              disabled={loading || submitting}
            >
              {loading && <option value="">加载中…</option>}
              {!loading &&
                bases.map((kb) => (
                  <option key={kb.id} value={kb.id}>
                    {kb.name}
                  </option>
                ))}
              {!loading && <option value="__new__">＋ 新建知识库</option>}
            </select>
          </label>

          {selectedKb === '__new__' && (
            <label className="tp-field">
              <span className="tp-field-label">新知识库名称</span>
              <input
                type="text"
                maxLength={40}
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="例如：框架选型资料"
              />
            </label>
          )}

          <label className="tp-checkline" style={{ marginTop: 10 }}>
            <input
              type="checkbox"
              checked={includeChat}
              onChange={(e) => setIncludeChat(e.target.checked)}
            />
            <span>同时存入这段对话（问题和回答）</span>
          </label>

          <p className="tp-field-hint" style={{ marginTop: 8 }}>
            入库后可在“知识库”页跨任务检索这些资料。
          </p>
          {error && <p className="tp-error-text">{error}</p>}
        </div>
        <footer className="tp-modal-footer">
          <button type="button" className="tp-btn" onClick={onClose}>
            取消
          </button>
          <button type="submit" className="tp-btn primary" disabled={submitting || loading}>
            {submitting ? '入库中…' : '确认入库'}
          </button>
        </footer>
      </form>
    </div>
  );
};
