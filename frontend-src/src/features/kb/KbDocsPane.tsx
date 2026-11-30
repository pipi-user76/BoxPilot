import React, { useMemo, useRef, useState } from 'react';
import type { KbDocumentSummary } from '../../types';
import { DOC_KIND_LABELS } from './kbUtils';

export interface KbDocsPaneProps {
  documents: KbDocumentSummary[];
  draftSelection: Set<string>;
  isSelectionDirty: boolean;
  uploading: boolean;
  disabled: boolean;
  onToggleDoc: (docId: string) => void;
  onSelectAll: (ids: string[]) => void;
  onClearSelection: () => void;
  onSaveSelection: () => void;
  onResetSelection: () => void;
  onUploadFile: (file: File) => Promise<void>;
  onAskDoc: (title: string) => void;
  onRefreshDoc: (docId: string) => Promise<void>;
  onDeleteDoc: (docId: string) => Promise<void>;
  onClose: () => void;
}

export const KbDocsPane: React.FC<KbDocsPaneProps> = ({
  documents,
  draftSelection,
  isSelectionDirty,
  uploading,
  disabled,
  onToggleDoc,
  onSelectAll,
  onClearSelection,
  onSaveSelection,
  onResetSelection,
  onUploadFile,
  onAskDoc,
  onRefreshDoc,
  onDeleteDoc,
  onClose,
}) => {
  const [search, setSearch] = useState('');
  const [kindFilter, setKindFilter] = useState('');
  const [busyDocId, setBusyDocId] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const filteredDocs = useMemo(() => {
    const term = search.trim().toLowerCase();
    return documents.filter((doc) => {
      if (kindFilter && doc.kind !== kindFilter) return false;
      if (!term) return true;
      return `${doc.title} ${doc.url || ''} ${doc.preview || ''}`.toLowerCase().includes(term);
    });
  }, [documents, search, kindFilter]);

  const handleFileChange = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    await onUploadFile(file);
  };

  const handleRefresh = async (docId: string) => {
    setBusyDocId(docId);
    try {
      await onRefreshDoc(docId);
    } finally {
      setBusyDocId(null);
    }
  };

  const handleDelete = async (docId: string) => {
    setBusyDocId(docId);
    try {
      await onDeleteDoc(docId);
    } finally {
      setBusyDocId(null);
    }
  };

  return (
    <aside className="bp-kb-docs" aria-label="知识库文档" data-testid="kb-docs-pane">
      <div className="bp-kb-pane-head">
        <strong>文档（{filteredDocs.length}）</strong>
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.txt,.md,text/plain,text/markdown,application/pdf"
            aria-label="上传知识库文档"
            style={{ display: 'none' }}
            onChange={(e) => void handleFileChange(e)}
          />
          <button
            type="button"
            className="bp-btn small primary"
            disabled={disabled || uploading}
            onClick={() => fileInputRef.current?.click()}
          >
            {uploading ? '上传中…' : '上传文档'}
          </button>
          <button
            type="button"
            className="bp-kb-icon-btn"
            aria-label="收起文档栏"
            title="收起文档栏"
            onClick={onClose}
          >
            ×
          </button>
        </div>
      </div>

      <div className="bp-kb-docs-filters">
        <div className="bp-kb-docs-filter-row">
          <input
            type="search"
            placeholder="搜索文档标题或来源…"
            aria-label="搜索文档"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <select
            aria-label="按类型筛选文档"
            value={kindFilter}
            onChange={(e) => setKindFilter(e.target.value)}
          >
            <option value="">全部类型</option>
            {Object.entries(DOC_KIND_LABELS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </div>

        <div className="bp-kb-docs-scope-bar">
          <span data-testid="kb-doc-selection-count">
            已选 {draftSelection.size} / {documents.length}
          </span>
          <div className="bp-kb-docs-scope-actions">
            <button
              type="button"
              className="bp-link-btn"
              disabled={documents.length === 0}
              onClick={() => onSelectAll(filteredDocs.map((d) => d.id))}
            >
              全选
            </button>
            <button
              type="button"
              className="bp-link-btn"
              disabled={draftSelection.size === 0}
              onClick={onClearSelection}
            >
              清空
            </button>
            <button
              type="button"
              className="bp-btn small primary"
              disabled={!isSelectionDirty}
              onClick={onSaveSelection}
            >
              保存范围
            </button>
            <button
              type="button"
              className="bp-btn small"
              disabled={!isSelectionDirty}
              onClick={onResetSelection}
            >
              重置
            </button>
          </div>
        </div>
      </div>

      <div className="bp-kb-doc-list" data-testid="kb-doc-list">
        {filteredDocs.length === 0 ? (
          <div className="bp-kb-side-empty">
            <strong>暂无匹配文档</strong>
            <span>支持上传 PDF、TXT、Markdown 文档，或从任务详情存入。</span>
          </div>
        ) : (
          filteredDocs.map((doc) => {
            const checked = draftSelection.has(doc.id);
            const isBusy = busyDocId === doc.id;
            return (
              <article
                key={doc.id}
                className={`bp-kb-doc-card ${checked ? 'is-selected' : ''}`}
                data-testid={`kb-doc-${doc.id}`}
              >
                <input
                  type="checkbox"
                  aria-label={`选择文档 ${doc.title}`}
                  checked={checked}
                  onChange={() => onToggleDoc(doc.id)}
                  style={{ marginTop: '3px' }}
                />
                <div className="bp-kb-doc-main">
                  <div className="bp-kb-doc-head">
                    <button
                      type="button"
                      className="bp-kb-doc-title"
                      onClick={() => onAskDoc(doc.title)}
                    >
                      {doc.title}
                    </button>
                    <span className="bp-kb-doc-kind">
                      {DOC_KIND_LABELS[doc.kind] || doc.kind || '文本'}
                    </span>
                  </div>
                  <p className="bp-kb-doc-preview">{doc.preview || '暂无正文摘要'}</p>
                  <div className="bp-kb-doc-meta">
                    <span>{new Date(doc.created_at).toLocaleString('zh-CN', { hour12: false })}</span>
                    <span>{doc.chunk_count} 段</span>
                    {doc.orphaned && <span>来源任务已删除</span>}
                  </div>
                  <div className="bp-kb-doc-actions">
                    <button
                      type="button"
                      className="bp-link-btn"
                      disabled={isBusy}
                      onClick={() => void handleRefresh(doc.id)}
                    >
                      刷新向量
                    </button>
                    <button
                      type="button"
                      className="bp-link-btn danger"
                      disabled={isBusy}
                      onClick={() => void handleDelete(doc.id)}
                    >
                      删除
                    </button>
                  </div>
                </div>
              </article>
            );
          })
        )}
      </div>
    </aside>
  );
};
