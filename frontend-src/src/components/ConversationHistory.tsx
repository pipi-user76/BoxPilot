import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { workspaceApi } from '../api';
import type { WorkspaceFolderRecord, WorkspaceRecord } from '../types';
import { ConfirmDialog } from './ConfirmDialog';

export const SESSIONS_CHANGED_EVENT = 'boxpilot:sessions-changed';

export function notifySessionsChanged(
  session?: Partial<WorkspaceRecord> & { id: string; name?: string; skipReload?: boolean },
) {
  window.dispatchEvent(new CustomEvent(SESSIONS_CHANGED_EVENT, { detail: session }));
}

function FolderIcon({ open = false, size = 15 }: { open?: boolean; size?: number }) {
  return open ? (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M3.5 7a2 2 0 0 1 2-2h4.1l2 2.2H18.5a2 2 0 0 1 2 2v1.3" />
      <path
        d="M3.5 10.5h17l-1.4 6.9a2 2 0 0 1-2 1.6H5.8a2 2 0 0 1-1.9-1.6l-0.4-6.9z"
        fill="currentColor"
        fillOpacity="0.12"
      />
    </svg>
  ) : (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path
        d="M3.5 7a2 2 0 0 1 2-2h4.1l2 2.2H18.5a2 2 0 0 1 2 2v7.8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V7z"
        fill="currentColor"
        fillOpacity="0.1"
      />
    </svg>
  );
}

function ChevronIcon() {
  return (
    <svg
      viewBox="0 0 16 16"
      width="12"
      height="12"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M6 4l4 4-4 4" />
    </svg>
  );
}

export function ConversationHistory() {
  const location = useLocation();
  const navigate = useNavigate();
  const [sessions, setSessions] = useState<WorkspaceRecord[]>([]);
  const [folders, setFolders] = useState<WorkspaceFolderRecord[]>([]);
  const [expandedFolders, setExpandedFolders] = useState<Record<string, boolean>>({});
  const [query, setQuery] = useState('');
  const [error, setError] = useState(false);
  const [open, setOpen] = useState(false);

  // 右侧三点菜单（支持会话菜单与文件夹菜单）
  const [openMenu, setOpenMenu] = useState<{
    kind: 'session' | 'folder';
    id: string;
    top: number;
    left: number;
  } | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  // 弹窗：删除会话 / 删除文件夹
  const [pendingDelete, setPendingDelete] = useState<WorkspaceRecord | null>(null);
  const [pendingDeleteFolder, setPendingDeleteFolder] = useState<WorkspaceFolderRecord | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');

  // 弹窗：重命名会话 / 重命名文件夹
  const [renameTarget, setRenameTarget] = useState<{
    kind: 'session' | 'folder';
    id: string;
    name: string;
  } | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [renameBusy, setRenameBusy] = useState(false);
  const [renameError, setRenameError] = useState('');

  // 弹窗：新建会话文件夹（支持选择已有历史对话）
  const [createFolderOpen, setCreateFolderOpen] = useState(false);
  const [newFolderName, setNewFolderName] = useState('');
  const [newFolderSessionIds, setNewFolderSessionIds] = useState<string[]>([]);
  const [createFolderBusy, setCreateFolderBusy] = useState(false);
  const [createFolderError, setCreateFolderError] = useState('');

  // 弹窗：将某会话加入文件夹
  const [moveSessionTarget, setMoveSessionTarget] = useState<WorkspaceRecord | null>(null);
  const [moveBusy, setMoveBusy] = useState(false);
  const [moveError, setMoveError] = useState('');
  const [quickFolderName, setQuickFolderName] = useState('');

  const load = useCallback((optimistic?: WorkspaceRecord) => {
    const foldersPromise =
      typeof workspaceApi.listFolders === 'function'
        ? workspaceApi.listFolders().catch(() => [] as WorkspaceFolderRecord[])
        : Promise.resolve([] as WorkspaceFolderRecord[]);

    void Promise.all([workspaceApi.list(), foldersPromise])
      .then(([list, folderList]) => {
        if (Array.isArray(folderList)) {
          setFolders(folderList);
        }
        if (!Array.isArray(list)) {
          if (!optimistic) setError(true);
          return;
        }
        const merged =
          optimistic && !list.some((item) => item.id === optimistic.id)
            ? [optimistic, ...list]
            : list;
        setSessions(merged);
        setError(false);
      })
      .catch(() => {
        if (!optimistic) setError(true);
      });
  }, []);

  useEffect(() => {
    load();
    const onChanged = (event: Event) => {
      const detail = (
        event as CustomEvent<(Partial<WorkspaceRecord> & { skipReload?: boolean }) | undefined>
      ).detail;
      if (detail?.id) {
        const nextItem: WorkspaceRecord = {
          id: detail.id,
          owner_id: detail.owner_id || '',
          name: detail.name || '新会话',
          description: detail.description || '',
          folder_id: detail.folder_id ?? null,
          resource_count: detail.resource_count ?? 0,
          created_at: detail.created_at || new Date().toISOString(),
          updated_at: new Date().toISOString(),
        };
        setSessions((prev) => {
          const exists = prev.find((item) => item.id === detail.id);
          const merged = exists
            ? {
                ...exists,
                ...detail,
                name: detail.name || exists.name,
                folder_id: 'folder_id' in detail ? detail.folder_id : exists.folder_id,
                updated_at: nextItem.updated_at,
              }
            : nextItem;
          return [merged, ...prev.filter((item) => item.id !== detail.id)];
        });
        setError(false);
        if (!detail.skipReload) {
          load(nextItem);
        }
        return;
      }
      load();
    };
    window.addEventListener(SESSIONS_CHANGED_EVENT, onChanged);
    return () => {
      window.removeEventListener(SESSIONS_CHANGED_EVENT, onChanged);
    };
  }, [load]);

  // 点击外部或按 Escape 关闭三点下拉菜单
  useEffect(() => {
    if (!openMenu) return;
    const onPointerDown = (e: MouseEvent) => {
      if (menuRef.current && menuRef.current.contains(e.target as Node)) return;
      setOpenMenu(null);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpenMenu(null);
    };
    window.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [openMenu]);

  const active = location.pathname.startsWith('/agent')
    ? new URLSearchParams(location.search).get('workspace')
    : null;

  // 若当前打开的会话在某文件夹内，自动展开该文件夹
  useEffect(() => {
    if (!active) return;
    const target = sessions.find((s) => s.id === active);
    if (target?.folder_id) {
      setExpandedFolders((prev) =>
        prev[target.folder_id!] ? prev : { ...prev, [target.folder_id!]: true },
      );
    }
  }, [active, sessions]);

  const folderMap = useMemo(() => new Map(folders.map((f) => [f.id, f])), [folders]);
  const trimmedQuery = query.trim().toLowerCase();

  const { folderGroups, ungroupedSessions, totalMatched } = useMemo(() => {
    const matches = (s: WorkspaceRecord) =>
      !trimmedQuery || s.name.toLowerCase().includes(trimmedQuery);
    const byFolder = new Map<string, WorkspaceRecord[]>();
    const ungrouped: WorkspaceRecord[] = [];
    for (const s of sessions) {
      if (!matches(s)) continue;
      if (s.folder_id && folderMap.has(s.folder_id)) {
        const list = byFolder.get(s.folder_id);
        if (list) list.push(s);
        else byFolder.set(s.folder_id, [s]);
      } else {
        ungrouped.push(s);
      }
    }
    const groups = folders
      .map((folder) => ({
        folder,
        items: byFolder.get(folder.id) || [],
      }))
      .filter((g) => !trimmedQuery || g.items.length > 0 || g.folder.name.toLowerCase().includes(trimmedQuery));
    const matchedCount = ungrouped.length + groups.reduce((acc, g) => acc + g.items.length, 0);
    return { folderGroups: groups, ungroupedSessions: ungrouped, totalMatched: matchedCount };
  }, [sessions, folders, folderMap, trimmedQuery]);

  function openMenuAt(kind: 'session' | 'folder', id: string, button: HTMLButtonElement) {
    if (openMenu && openMenu.kind === kind && openMenu.id === id) {
      setOpenMenu(null);
      return;
    }
    const rect = button.getBoundingClientRect();
    const menuWidth = 148;
    const left = Math.min(
      Math.max(8, rect.right - menuWidth + 12),
      Math.max(8, window.innerWidth - menuWidth - 8),
    );
    const top = Math.min(rect.bottom + 4, Math.max(8, window.innerHeight - 140));
    setOpenMenu({ kind, id, top, left });
  }

  async function confirmRemoveSession() {
    if (!pendingDelete || deleting) return;
    const target = pendingDelete;
    setDeleting(true);
    setDeleteError('');
    try {
      await workspaceApi.delete(target.id);
      setSessions((prev) => prev.filter((item) => item.id !== target.id));
      setPendingDelete(null);
      if (active === target.id) {
        navigate('/work', { replace: true });
      }
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : '删除会话失败，请重试');
    } finally {
      setDeleting(false);
    }
  }

  async function confirmRemoveFolder() {
    if (!pendingDeleteFolder || deleting) return;
    const target = pendingDeleteFolder;
    setDeleting(true);
    setDeleteError('');
    try {
      await workspaceApi.deleteFolder(target.id);
      setFolders((prev) => prev.filter((f) => f.id !== target.id));
      setSessions((prev) =>
        prev.map((s) => (s.folder_id === target.id ? { ...s, folder_id: null } : s)),
      );
      setPendingDeleteFolder(null);
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : '删除文件夹失败，请重试');
    } finally {
      setDeleting(false);
    }
  }

  async function submitRename() {
    if (!renameTarget || renameBusy) return;
    const trimmed = renameValue.trim();
    if (!trimmed) {
      setRenameError('名称不能为空');
      return;
    }
    setRenameBusy(true);
    setRenameError('');
    try {
      if (renameTarget.kind === 'session') {
        const updated = await workspaceApi.update(renameTarget.id, { name: trimmed });
        setSessions((prev) =>
          prev.map((item) => (item.id === updated.id ? { ...item, name: updated.name } : item)),
        );
        notifySessionsChanged({ ...updated, skipReload: true });
      } else {
        const updated = await workspaceApi.renameFolder(renameTarget.id, trimmed);
        setFolders((prev) =>
          prev.map((item) => (item.id === updated.id ? { ...item, name: updated.name } : item)),
        );
      }
      setRenameTarget(null);
    } catch (e) {
      setRenameError(e instanceof Error ? e.message : '重命名失败');
    } finally {
      setRenameBusy(false);
    }
  }

  async function submitCreateFolder() {
    if (createFolderBusy) return;
    const trimmed = newFolderName.trim();
    if (!trimmed) {
      setCreateFolderError('请输入文件夹名称');
      return;
    }
    setCreateFolderBusy(true);
    setCreateFolderError('');
    try {
      const created = await workspaceApi.createFolder(trimmed, newFolderSessionIds);
      setFolders((prev) => [created, ...prev]);
      if (newFolderSessionIds.length > 0) {
        const idSet = new Set(newFolderSessionIds);
        setSessions((prev) =>
          prev.map((s) => (idSet.has(s.id) ? { ...s, folder_id: created.id } : s)),
        );
      }
      setExpandedFolders((prev) => ({ ...prev, [created.id]: true }));
      setCreateFolderOpen(false);
      setNewFolderName('');
      setNewFolderSessionIds([]);
    } catch (e) {
      setCreateFolderError(e instanceof Error ? e.message : '创建文件夹失败');
    } finally {
      setCreateFolderBusy(false);
    }
  }

  async function moveSessionToFolder(session: WorkspaceRecord, folderId: string | null) {
    if (moveBusy) return;
    setMoveBusy(true);
    setMoveError('');
    try {
      const updated = await workspaceApi.update(session.id, { folder_id: folderId });
      setSessions((prev) =>
        prev.map((item) =>
          item.id === updated.id ? { ...item, folder_id: updated.folder_id ?? null } : item,
        ),
      );
      if (folderId) {
        setExpandedFolders((prev) => ({ ...prev, [folderId]: true }));
      }
      setMoveSessionTarget(null);
      setQuickFolderName('');
    } catch (e) {
      setMoveError(e instanceof Error ? e.message : '移动会话失败');
    } finally {
      setMoveBusy(false);
    }
  }

  async function createQuickFolderAndMove(session: WorkspaceRecord) {
    const trimmed = quickFolderName.trim();
    if (!trimmed || moveBusy) return;
    setMoveBusy(true);
    setMoveError('');
    try {
      const created = await workspaceApi.createFolder(trimmed, [session.id]);
      setFolders((prev) => [created, ...prev]);
      setSessions((prev) =>
        prev.map((s) => (s.id === session.id ? { ...s, folder_id: created.id } : s)),
      );
      setExpandedFolders((prev) => ({ ...prev, [created.id]: true }));
      setMoveSessionTarget(null);
      setQuickFolderName('');
    } catch (e) {
      setMoveError(e instanceof Error ? e.message : '新建并移入失败');
    } finally {
      setMoveBusy(false);
    }
  }

  function renderSessionRow(session: WorkspaceRecord, nested = false) {
    return (
      <div
        key={session.id}
        className={`bp-chat-history-item ${nested ? 'is-nested' : ''} ${
          openMenu?.kind === 'session' && openMenu.id === session.id ? 'is-menu-open' : ''
        }`}
      >
        <Link
          to={`/agent?workspace=${encodeURIComponent(session.id)}`}
          title={session.name}
          aria-current={session.id === active ? 'page' : undefined}
          onClick={() => setOpen(false)}
        >
          {session.name}
        </Link>
        <button
          type="button"
          className="bp-chat-more"
          aria-label={`更多操作 ${session.name}`}
          aria-haspopup="menu"
          aria-expanded={openMenu?.kind === 'session' && openMenu.id === session.id}
          title="更多操作"
          onClick={(e) => {
            e.stopPropagation();
            openMenuAt('session', session.id, e.currentTarget);
          }}
        >
          ⋯
        </button>
      </div>
    );
  }

  const activeMenuSession =
    openMenu?.kind === 'session' ? sessions.find((s) => s.id === openMenu.id) || null : null;
  const activeMenuFolder =
    openMenu?.kind === 'folder' ? folders.find((f) => f.id === openMenu.id) || null : null;

  return (
    <section className={`bp-chat-history ${open ? 'is-open' : ''}`} aria-label="会话历史">
      <button
        type="button"
        className="bp-chat-toggle"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
      >
        会话
      </button>
      <div className="bp-chat-history-content">
        <div className="bp-chat-primary-actions">
          <Link className="bp-chat-new" to="/work" onClick={() => setOpen(false)}>
            + 新建会话
          </Link>
          <button
            type="button"
            className="bp-chat-new-folder"
            onClick={() => {
              setNewFolderName('');
              setNewFolderSessionIds([]);
              setCreateFolderError('');
              setCreateFolderOpen(true);
            }}
          >
            + 新建会话文件夹
          </button>
        </div>

        {(sessions.length > 0 || folders.length > 0 || query) && (
          <div className="bp-chat-search">
            <input
              type="search"
              aria-label="搜索历史会话"
              placeholder="搜索会话…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            {query && (
              <button
                type="button"
                className="bp-chat-search-clear"
                aria-label="清空会话搜索"
                onClick={() => setQuery('')}
              >
                ×
              </button>
            )}
          </div>
        )}

        <div className="bp-chat-history-list">
          {folderGroups.length > 0 && (
            <div className="bp-chat-folders" aria-label="会话文件夹">
              <h2>会话文件夹</h2>
              {folderGroups.map(({ folder, items }) => {
                const isExpanded = trimmedQuery ? true : Boolean(expandedFolders[folder.id]);
                return (
                  <div key={folder.id} className="bp-chat-folder-group">
                    <div
                      className={`bp-chat-folder-row ${
                        openMenu?.kind === 'folder' && openMenu.id === folder.id ? 'is-menu-open' : ''
                      }`}
                    >
                      <button
                        type="button"
                        className="bp-chat-folder-toggle"
                        aria-expanded={isExpanded}
                        onClick={() =>
                          setExpandedFolders((prev) => ({
                            ...prev,
                            [folder.id]: !prev[folder.id],
                          }))
                        }
                      >
                        <span
                          className={`bp-chat-folder-caret ${isExpanded ? 'is-open' : ''}`}
                          aria-hidden="true"
                        >
                          <ChevronIcon />
                        </span>
                        <span className="bp-chat-folder-icon" aria-hidden="true">
                          <FolderIcon open={isExpanded} />
                        </span>
                        <span className="bp-chat-folder-name" title={folder.name}>
                          {folder.name}
                        </span>
                        <span className="bp-chat-folder-count">{items.length}</span>
                      </button>
                      <button
                        type="button"
                        className="bp-chat-more"
                        aria-label={`文件夹操作 ${folder.name}`}
                        aria-haspopup="menu"
                        aria-expanded={openMenu?.kind === 'folder' && openMenu.id === folder.id}
                        title="文件夹操作"
                        onClick={(e) => {
                          e.stopPropagation();
                          openMenuAt('folder', folder.id, e.currentTarget);
                        }}
                      >
                        ⋯
                      </button>
                    </div>
                    {isExpanded && (
                      <div className="bp-chat-folder-items">
                        {items.length > 0 ? (
                          items.map((session) => renderSessionRow(session, true))
                        ) : (
                          <p className="bp-chat-folder-empty">文件夹内暂无对话</p>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          <h2>历史会话</h2>
          {ungroupedSessions.map((session) => renderSessionRow(session, false))}

          {error ? (
            <div className="bp-chat-history-empty">
              <span role="status">读取失败</span>
              <button type="button" onClick={() => load()}>
                重试
              </button>
            </div>
          ) : sessions.length === 0 ? (
            <p>暂无会话</p>
          ) : trimmedQuery && totalMatched === 0 ? (
            <p>未找到匹配会话</p>
          ) : (
            ungroupedSessions.length === 0 &&
            folderGroups.length > 0 &&
            !trimmedQuery && <p>全部会话已归入文件夹</p>
          )}
        </div>
      </div>

      {/* 三点省略号操作菜单 */}
      {openMenu &&
        (activeMenuSession || activeMenuFolder) &&
        createPortal(
          <div
            ref={menuRef}
            className="bp-chat-context-menu"
            role="menu"
            style={{ top: `${openMenu.top}px`, left: `${openMenu.left}px` }}
          >
            {activeMenuSession && (
              <>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setRenameTarget({
                      kind: 'session',
                      id: activeMenuSession.id,
                      name: activeMenuSession.name,
                    });
                    setRenameValue(activeMenuSession.name);
                    setRenameError('');
                    setOpenMenu(null);
                  }}
                >
                  重命名
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMoveSessionTarget(activeMenuSession);
                    setMoveError('');
                    setQuickFolderName('');
                    setOpenMenu(null);
                  }}
                >
                  加入文件夹
                </button>
                <button
                  type="button"
                  role="menuitem"
                  className="is-danger"
                  onClick={() => {
                    setDeleteError('');
                    setPendingDelete(activeMenuSession);
                    setOpenMenu(null);
                  }}
                >
                  删除对话
                </button>
              </>
            )}
            {activeMenuFolder && (
              <>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setRenameTarget({
                      kind: 'folder',
                      id: activeMenuFolder.id,
                      name: activeMenuFolder.name,
                    });
                    setRenameValue(activeMenuFolder.name);
                    setRenameError('');
                    setOpenMenu(null);
                  }}
                >
                  重命名文件夹
                </button>
                <button
                  type="button"
                  role="menuitem"
                  className="is-danger"
                  onClick={() => {
                    setDeleteError('');
                    setPendingDeleteFolder(activeMenuFolder);
                    setOpenMenu(null);
                  }}
                >
                  删除文件夹
                </button>
              </>
            )}
          </div>,
          document.body,
        )}

      {/* 新建会话文件夹弹窗 */}
      {createFolderOpen &&
        createPortal(
          <div
            className="bp-confirm-backdrop"
            role="dialog"
            aria-modal="true"
            aria-label="新建会话文件夹"
            onClick={(e) => {
              if (e.target === e.currentTarget && !createFolderBusy) setCreateFolderOpen(false);
            }}
          >
            <div className="bp-confirm-modal bp-folder-modal">
              <div className="bp-confirm-head">
                <h3>新建会话文件夹</h3>
                <button
                  type="button"
                  className="bp-confirm-close"
                  aria-label="关闭"
                  disabled={createFolderBusy}
                  onClick={() => setCreateFolderOpen(false)}
                >
                  ×
                </button>
              </div>
              <form
                className="bp-folder-form"
                onSubmit={(e) => {
                  e.preventDefault();
                  void submitCreateFolder();
                }}
              >
                <label className="bp-folder-field">
                  <span>文件夹名称</span>
                  <input
                    type="text"
                    aria-label="文件夹名称"
                    placeholder="例如：竞品调研、仓库体检…"
                    maxLength={60}
                    autoFocus
                    disabled={createFolderBusy}
                    value={newFolderName}
                    onChange={(e) => setNewFolderName(e.target.value)}
                  />
                </label>
                {sessions.length > 0 && (
                  <div className="bp-folder-picker">
                    <span className="bp-folder-picker-label">
                      选择要加入的历史对话（可选，已选 {newFolderSessionIds.length} 个）
                    </span>
                    <div className="bp-folder-picker-list">
                      {sessions.map((s) => {
                        const checked = newFolderSessionIds.includes(s.id);
                        const currentFolder = s.folder_id ? folderMap.get(s.folder_id) : null;
                        return (
                          <label key={s.id} className="bp-folder-picker-item">
                            <input
                              type="checkbox"
                              disabled={createFolderBusy}
                              checked={checked}
                              onChange={(e) => {
                                setNewFolderSessionIds((prev) =>
                                  e.target.checked
                                    ? [...prev, s.id]
                                    : prev.filter((id) => id !== s.id),
                                );
                              }}
                            />
                            <span className="bp-folder-picker-name">{s.name}</span>
                            {currentFolder && (
                              <small className="bp-folder-picker-tag">{currentFolder.name}</small>
                            )}
                          </label>
                        );
                      })}
                    </div>
                  </div>
                )}
                {createFolderError && (
                  <p className="bp-confirm-error" role="alert">
                    {createFolderError}
                  </p>
                )}
                <div className="bp-confirm-foot">
                  <button
                    type="button"
                    className="bp-confirm-btn"
                    disabled={createFolderBusy}
                    onClick={() => setCreateFolderOpen(false)}
                  >
                    取消
                  </button>
                  <button
                    type="submit"
                    className="bp-confirm-btn primary"
                    disabled={createFolderBusy || !newFolderName.trim()}
                  >
                    {createFolderBusy ? '创建中…' : '创建文件夹'}
                  </button>
                </div>
              </form>
            </div>
          </div>,
          document.body,
        )}

      {/* 重命名弹窗（会话 / 文件夹共用） */}
      {renameTarget &&
        createPortal(
          <div
            className="bp-confirm-backdrop"
            role="dialog"
            aria-modal="true"
            aria-label={renameTarget.kind === 'session' ? '重命名会话' : '重命名文件夹'}
            onClick={(e) => {
              if (e.target === e.currentTarget && !renameBusy) setRenameTarget(null);
            }}
          >
            <div className="bp-confirm-modal">
              <div className="bp-confirm-head">
                <h3>{renameTarget.kind === 'session' ? '重命名会话' : '重命名文件夹'}</h3>
                <button
                  type="button"
                  className="bp-confirm-close"
                  aria-label="关闭"
                  disabled={renameBusy}
                  onClick={() => setRenameTarget(null)}
                >
                  ×
                </button>
              </div>
              <form
                className="bp-folder-form"
                onSubmit={(e) => {
                  e.preventDefault();
                  void submitRename();
                }}
              >
                <label className="bp-folder-field">
                  <span>新名称</span>
                  <input
                    type="text"
                    aria-label="新名称"
                    maxLength={renameTarget.kind === 'session' ? 80 : 60}
                    autoFocus
                    disabled={renameBusy}
                    value={renameValue}
                    onChange={(e) => setRenameValue(e.target.value)}
                  />
                </label>
                {renameError && (
                  <p className="bp-confirm-error" role="alert">
                    {renameError}
                  </p>
                )}
                <div className="bp-confirm-foot">
                  <button
                    type="button"
                    className="bp-confirm-btn"
                    disabled={renameBusy}
                    onClick={() => setRenameTarget(null)}
                  >
                    取消
                  </button>
                  <button
                    type="submit"
                    className="bp-confirm-btn primary"
                    disabled={renameBusy || !renameValue.trim()}
                  >
                    {renameBusy ? '保存中…' : '保存'}
                  </button>
                </div>
              </form>
            </div>
          </div>,
          document.body,
        )}

      {/* 加入文件夹弹窗 */}
      {moveSessionTarget &&
        createPortal(
          <div
            className="bp-confirm-backdrop"
            role="dialog"
            aria-modal="true"
            aria-label="加入文件夹"
            onClick={(e) => {
              if (e.target === e.currentTarget && !moveBusy) setMoveSessionTarget(null);
            }}
          >
            <div className="bp-confirm-modal">
              <div className="bp-confirm-head">
                <h3>加入文件夹</h3>
                <button
                  type="button"
                  className="bp-confirm-close"
                  aria-label="关闭"
                  disabled={moveBusy}
                  onClick={() => setMoveSessionTarget(null)}
                >
                  ×
                </button>
              </div>
              <p className="bp-confirm-desc">
                选择要将「{moveSessionTarget.name}」归入的会话文件夹：
              </p>
              <div className="bp-folder-move-list">
                {folders.map((folder) => {
                  const isCurrent = moveSessionTarget.folder_id === folder.id;
                  return (
                    <button
                      key={folder.id}
                      type="button"
                      className={`bp-folder-move-item ${isCurrent ? 'is-active' : ''}`}
                      disabled={moveBusy}
                      onClick={() => void moveSessionToFolder(moveSessionTarget, folder.id)}
                    >
                      <span className="bp-folder-move-item-label">
                        <span className="bp-chat-folder-icon" aria-hidden="true">
                          <FolderIcon size={15} />
                        </span>
                        <span>{folder.name}</span>
                      </span>
                      {isCurrent && <small>当前所在</small>}
                    </button>
                  );
                })}
                {folders.length === 0 && (
                  <p className="bp-folder-empty-hint">暂无文件夹，可在下方直接新建并加入。</p>
                )}
                {moveSessionTarget.folder_id && (
                  <button
                    type="button"
                    className="bp-folder-move-item is-ungroup"
                    disabled={moveBusy}
                    onClick={() => void moveSessionToFolder(moveSessionTarget, null)}
                  >
                    移出当前文件夹（放回历史会话）
                  </button>
                )}
              </div>
              <form
                className="bp-folder-quick-create"
                onSubmit={(e) => {
                  e.preventDefault();
                  void createQuickFolderAndMove(moveSessionTarget);
                }}
              >
                <input
                  type="text"
                  aria-label="快速新建文件夹名称"
                  placeholder="新建文件夹并立即加入…"
                  maxLength={60}
                  disabled={moveBusy}
                  value={quickFolderName}
                  onChange={(e) => setQuickFolderName(e.target.value)}
                />
                <button
                  type="submit"
                  className="bp-confirm-btn primary"
                  disabled={moveBusy || !quickFolderName.trim()}
                >
                  新建并加入
                </button>
              </form>
              {moveError && (
                <p className="bp-confirm-error" role="alert">
                  {moveError}
                </p>
              )}
              <div className="bp-confirm-foot">
                <button
                  type="button"
                  className="bp-confirm-btn"
                  disabled={moveBusy}
                  onClick={() => setMoveSessionTarget(null)}
                >
                  关闭
                </button>
              </div>
            </div>
          </div>,
          document.body,
        )}

      {/* 删除会话二次确认弹窗 */}
      <ConfirmDialog
        open={pendingDelete !== null}
        title="确认删除历史会话"
        description={`确定要删除历史会话「${pendingDelete?.name || ''}」吗？删除后该会话内的对话记录与未归档产物将一并移除，且无法恢复。`}
        confirmLabel="确认删除"
        cancelLabel="取消"
        danger
        busy={deleting}
        error={deleteError}
        onCancel={() => {
          if (!deleting) {
            setPendingDelete(null);
            setDeleteError('');
          }
        }}
        onConfirm={() => void confirmRemoveSession()}
      />

      {/* 删除文件夹二次确认弹窗（仅解散不删对话） */}
      <ConfirmDialog
        open={pendingDeleteFolder !== null}
        title="确认删除会话文件夹"
        description={`确定要删除文件夹「${pendingDeleteFolder?.name || ''}」吗？仅解散该文件夹，其中的历史对话会保留在「历史会话」列表中，不会被删除。`}
        confirmLabel="确认删除"
        cancelLabel="取消"
        danger
        busy={deleting}
        error={deleteError}
        onCancel={() => {
          if (!deleting) {
            setPendingDeleteFolder(null);
            setDeleteError('');
          }
        }}
        onConfirm={() => void confirmRemoveFolder()}
      />
    </section>
  );
}
