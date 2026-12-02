import React, { useRef, useState } from 'react';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import type { NormalizedConversation } from './kbUtils';

export interface KbSessionsPaneProps {
  conversations: NormalizedConversation[];
  activeId: string;
  disabled: boolean;
  onSelect: (id: string) => void;
  onNewChat: () => void;
  onRename: (id: string, title: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
}

export const KbSessionsPane: React.FC<KbSessionsPaneProps> = ({
  conversations,
  activeId,
  disabled,
  onSelect,
  onNewChat,
  onRename,
  onDelete,
}) => {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState('');
  const [busyId, setBusyId] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<NormalizedConversation | null>(null);
  const [deleteError, setDeleteError] = useState('');
  const cancellingRef = useRef(false);

  const startRename = (conv: NormalizedConversation) => {
    cancellingRef.current = false;
    setEditingId(conv.id);
    setEditingTitle(conv.title);
  };

  const cancelRename = () => {
    cancellingRef.current = true;
    setEditingId(null);
    setEditingTitle('');
  };

  const commitRename = async (id: string) => {
    if (cancellingRef.current) {
      cancellingRef.current = false;
      return;
    }
    const trimmed = editingTitle.trim();
    setEditingId(null);
    if (!trimmed) return;
    setBusyId(id);
    try {
      await onRename(id, trimmed);
    } finally {
      setBusyId(null);
    }
  };

  const confirmDelete = async () => {
    if (!pendingDelete || busyId) return;
    const target = pendingDelete;
    setBusyId(target.id);
    setDeleteError('');
    try {
      await onDelete(target.id);
      setPendingDelete(null);
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : '删除会话失败，请重试');
    } finally {
      setBusyId(null);
    }
  };

  return (
    <aside className="bp-kb-sessions" aria-label="会话列表">
      <div className="bp-kb-pane-head">
        <strong>会话</strong>
        <button
          type="button"
          className="bp-btn small primary"
          disabled={disabled}
          onClick={onNewChat}
        >
          新建对话
        </button>
      </div>

      <div className="bp-kb-session-list" data-testid="kb-sessions-list">
        {conversations.length === 0 ? (
          <div className="bp-kb-side-empty">
            <strong>暂无会话</strong>
            <span>提问后会自动保存到这里</span>
          </div>
        ) : (
          conversations.map((conv) => {
            const isActive = conv.id === activeId;
            const isEditing = editingId === conv.id;
            const dateLabel = conv.updatedAt
              ? new Date(conv.updatedAt).toLocaleDateString('zh-CN')
              : '';
            return (
              <div
                key={conv.id}
                className={`bp-kb-session-item ${isActive ? 'is-active' : ''}`}
                data-testid={`kb-session-${conv.id}`}
              >
                {isEditing ? (
                  <form
                    style={{ display: 'flex', gap: '4px', flex: 1 }}
                    onSubmit={(e) => {
                      e.preventDefault();
                      void commitRename(conv.id);
                    }}
                  >
                    <input
                      type="text"
                      aria-label="会话名称"
                      value={editingTitle}
                      autoFocus
                      onChange={(e) => setEditingTitle(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Escape') {
                          e.preventDefault();
                          e.stopPropagation();
                          cancelRename();
                        }
                      }}
                      onBlur={() => void commitRename(conv.id)}
                      style={{
                        flex: 1,
                        minWidth: 0,
                        height: '26px',
                        padding: '0 6px',
                        border: '1px solid var(--primary)',
                        borderRadius: '6px',
                        fontSize: '12.5px',
                      }}
                    />
                  </form>
                ) : (
                  <>
                    <button
                      type="button"
                      className="bp-kb-session-main"
                      onClick={() => onSelect(conv.id)}
                    >
                      <span className="bp-kb-session-title">{conv.title}</span>
                      <span className="bp-kb-session-meta">
                        {conv.count} 问{dateLabel ? ` · ${dateLabel}` : ''}
                      </span>
                    </button>
                    <div className="bp-kb-session-actions">
                      <button
                        type="button"
                        className="bp-kb-icon-btn"
                        title="重命名会话"
                        aria-label={`重命名会话 ${conv.title}`}
                        disabled={busyId === conv.id}
                        onClick={() => startRename(conv)}
                      >
                        ✎
                      </button>
                      <button
                        type="button"
                        className="bp-kb-icon-btn danger"
                        title="删除会话"
                        aria-label={`删除会话 ${conv.title}`}
                        disabled={busyId === conv.id}
                        onClick={() => {
                          setDeleteError('');
                          setPendingDelete(conv);
                        }}
                      >
                        ×
                      </button>
                    </div>
                  </>
                )}
              </div>
            );
          })
        )}
      </div>
      <ConfirmDialog
        open={pendingDelete !== null}
        title="确认删除历史会话"
        description={`确定要删除历史会话「${pendingDelete?.title || ''}」吗？删除后该会话内的问答记录将无法恢复。`}
        confirmLabel="确认删除"
        cancelLabel="取消"
        danger
        busy={Boolean(pendingDelete && busyId === pendingDelete.id)}
        error={deleteError}
        onCancel={() => {
          if (!busyId) {
            setPendingDelete(null);
            setDeleteError('');
          }
        }}
        onConfirm={() => void confirmDelete()}
      />
    </aside>
  );
};
