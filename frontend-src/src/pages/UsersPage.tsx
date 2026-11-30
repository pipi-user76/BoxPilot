import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiError, authApi } from '../api';
import { useAuth } from '../contexts/AuthContext';
import type { UserRecord } from '../types';
import '../features/users/users.css';

const DEFAULT_RESET_PASSWORD = '12345678';
const USERNAME_PATTERN = /^[A-Za-z0-9_.-]{3,32}$/;

function formatTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('zh-CN', { hour12: false });
}

function shortTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

function errorMessage(err: unknown): string {
  if (err instanceof ApiError || err instanceof Error) {
    return err.message;
  }
  return '操作失败，请稍后重试';
}

export const UsersPage: React.FC = () => {
  const { user: currentUser, loading: authLoading } = useAuth();
  const [users, setUsers] = useState<UserRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [listError, setListError] = useState('');
  const [notice, setNotice] = useState('');
  const [search, setSearch] = useState('');

  // Create modal
  const [createOpen, setCreateOpen] = useState(false);
  const [newUsername, setNewUsername] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [newRole, setNewRole] = useState<'user' | 'admin'>('user');
  const [createError, setCreateError] = useState('');
  const [creating, setCreating] = useState(false);

  // Reset password modal
  const [resetTarget, setResetTarget] = useState<UserRecord | null>(null);
  const [resetPasswordValue, setResetPasswordValue] = useState(DEFAULT_RESET_PASSWORD);
  const [resetError, setResetError] = useState('');
  const [resetting, setResetting] = useState(false);

  // Delete modal
  const [deleteTarget, setDeleteTarget] = useState<UserRecord | null>(null);
  const [deleteError, setDeleteError] = useState('');
  const [deleting, setDeleting] = useState(false);

  const loadUsers = useCallback(async () => {
    setLoading(true);
    setListError('');
    try {
      const list = await authApi.listUsers();
      setUsers(Array.isArray(list) ? list : []);
    } catch (err) {
      setListError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!authLoading && currentUser?.is_admin) {
      void loadUsers();
    }
  }, [authLoading, currentUser?.is_admin, loadUsers]);

  useEffect(() => {
    if (!createOpen && !resetTarget && !deleteTarget) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      if (deleteTarget) setDeleteTarget(null);
      else if (resetTarget) setResetTarget(null);
      else if (createOpen) setCreateOpen(false);
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [createOpen, resetTarget, deleteTarget]);

  const filteredUsers = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return users;
    return users.filter((u) => {
      const roleText = u.is_admin ? '管理员 admin' : '普通用户 user';
      return u.username.toLowerCase().includes(q) || roleText.includes(q);
    });
  }, [users, search]);

  if (authLoading) {
    return (
      <div className="bp-users-page">
        <div className="bp-users-empty">正在加载账号信息…</div>
      </div>
    );
  }

  if (!currentUser?.is_admin) {
    return (
      <div className="bp-users-page">
        <div className="bp-users-guard" role="alert" data-testid="users-admin-guard">
          <h2>仅管理员可访问账号管理</h2>
          <p>当前账号（{currentUser?.username || '未知用户'}）没有管理员权限，无法查看或管理系统用户。</p>
          <div>
            <Link to="/task_list.html" className="bp-btn primary">
              返回任务工作台
            </Link>
          </div>
        </div>
      </div>
    );
  }

  const openCreateModal = () => {
    setNewUsername('');
    setNewPassword('');
    setNewRole('user');
    setCreateError('');
    setCreateOpen(true);
  };

  const handleCreateSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = newUsername.trim();
    if (!USERNAME_PATTERN.test(trimmed)) {
      setCreateError('用户名只能包含字母、数字、下划线、点或短横线，长度 3 到 32 位');
      return;
    }
    if (newPassword.length < 8) {
      setCreateError('密码长度至少 8 位');
      return;
    }
    setCreating(true);
    setCreateError('');
    try {
      await authApi.createUser({
        username: trimmed,
        password: newPassword,
        is_admin: newRole === 'admin',
      });
      setCreateOpen(false);
      setNotice(`已创建账号「${trimmed}」。`);
      await loadUsers();
    } catch (err) {
      setCreateError(errorMessage(err));
    } finally {
      setCreating(false);
    }
  };

  const openResetModal = (target: UserRecord) => {
    setResetTarget(target);
    setResetPasswordValue(DEFAULT_RESET_PASSWORD);
    setResetError('');
  };

  const handleResetConfirm = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!resetTarget) return;
    if (resetPasswordValue.length < 8) {
      setResetError('新密码长度至少 8 位');
      return;
    }
    setResetting(true);
    setResetError('');
    try {
      await authApi.resetPassword(resetTarget.id, { password: resetPasswordValue });
      const uname = resetTarget.username;
      setResetTarget(null);
      setNotice(`已将账号「${uname}」的密码重置，旧密码立即失效。`);
    } catch (err) {
      setResetError(errorMessage(err));
    } finally {
      setResetting(false);
    }
  };

  const openDeleteModal = (target: UserRecord) => {
    setDeleteTarget(target);
    setDeleteError('');
  };

  const handleDeleteConfirm = async () => {
    if (!deleteTarget) return;
    setDeleting(true);
    setDeleteError('');
    try {
      await authApi.deleteUser(deleteTarget.id);
      const uname = deleteTarget.username;
      setDeleteTarget(null);
      setNotice(`已删除账号「${uname}」。`);
      await loadUsers();
    } catch (err) {
      setDeleteError(errorMessage(err));
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="bp-users-page">
      <div className="bp-users-container">
        <div className="bp-users-header">
          <div className="bp-users-header-meta">
            <h2>账号管理</h2>
            <span className="bp-users-count" data-testid="users-count">
              {users.length} 个账号
            </span>
          </div>
          <div className="bp-users-actions">
            <input
              type="search"
              className="bp-users-search"
              placeholder="搜索用户名或角色…"
              aria-label="搜索账号"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <button
              type="button"
              className="bp-btn"
              onClick={() => void loadUsers()}
              disabled={loading}
            >
              {loading ? '刷新中…' : '刷新'}
            </button>
            <button type="button" className="bp-btn primary" onClick={openCreateModal}>
              新建账号
            </button>
          </div>
        </div>

        {listError && (
          <div className="bp-users-banner is-error" role="alert">
            <span>{listError}</span>
          </div>
        )}

        {notice && (
          <div className="bp-users-banner is-success" role="status">
            <span>{notice}</span>
            <button
              type="button"
              className="bp-btn small"
              aria-label="关闭提示"
              onClick={() => setNotice('')}
            >
              关闭
            </button>
          </div>
        )}

        <div className="bp-users-panel">
          <div className="bp-user-head">
            <span>账号</span>
            <span>角色</span>
            <span>创建时间</span>
            <span>操作</span>
          </div>
          {loading && users.length === 0 ? (
            <div className="bp-users-empty">正在加载账号列表…</div>
          ) : filteredUsers.length === 0 ? (
            <div className="bp-users-empty">没有匹配的账号</div>
          ) : (
            filteredUsers.map((item) => {
              const isSelf = item.id === currentUser.id;
              return (
                <div key={item.id} className="bp-user-row" data-testid={`user-row-${item.username}`}>
                  <div className="bp-user-main">
                    <span className="bp-user-avatar" aria-hidden="true">
                      {item.username.slice(0, 1).toUpperCase()}
                    </span>
                    <div className="bp-user-text">
                      <strong>
                        {item.username}
                        {isSelf ? '（当前）' : ''}
                      </strong>
                      <small>
                        {item.last_login_at ? `最近登录 ${shortTime(item.last_login_at)}` : '尚未登录'}
                      </small>
                    </div>
                  </div>
                  <span className="bp-role-badge" data-role={item.is_admin ? 'admin' : 'user'}>
                    {item.is_admin ? '管理员' : '普通用户'}
                  </span>
                  <span className="bp-user-created">{formatTime(item.created_at)}</span>
                  <div className="bp-user-actions">
                    <button
                      type="button"
                      className="bp-btn small"
                      onClick={() => openResetModal(item)}
                    >
                      重置密码
                    </button>
                    <button
                      type="button"
                      className="bp-btn danger small"
                      disabled={isSelf}
                      title={isSelf ? '不能删除当前登录的账号' : `删除 ${item.username}`}
                      onClick={() => openDeleteModal(item)}
                    >
                      删除
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {createOpen && (
        <div
          className="bp-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="create-user-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) setCreateOpen(false);
          }}
        >
          <form className="bp-modal" onSubmit={(e) => void handleCreateSubmit(e)}>
            <div className="bp-modal-head">
              <h3 id="create-user-title">新建账号</h3>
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
              <label htmlFor="new-username">用户名</label>
              <input
                id="new-username"
                type="text"
                autoFocus
                placeholder="3-32 位字母、数字、下划线、点或短横线"
                value={newUsername}
                onChange={(e) => setNewUsername(e.target.value)}
                required
              />
            </div>
            <div className="bp-field">
              <label htmlFor="new-password">初始密码</label>
              <input
                id="new-password"
                type="password"
                placeholder="至少 8 位"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                required
              />
            </div>
            <div className="bp-field">
              <label htmlFor="new-role">角色</label>
              <select
                id="new-role"
                value={newRole}
                onChange={(e) => setNewRole(e.target.value === 'admin' ? 'admin' : 'user')}
              >
                <option value="user">普通用户</option>
                <option value="admin">管理员</option>
              </select>
            </div>
            {createError && (
              <p className="bp-modal-error" role="alert">
                {createError}
              </p>
            )}
            <div className="bp-modal-foot">
              <button type="button" className="bp-btn" onClick={() => setCreateOpen(false)}>
                取消
              </button>
              <button type="submit" className="bp-btn primary" disabled={creating}>
                {creating ? '创建中…' : '创建账号'}
              </button>
            </div>
          </form>
        </div>
      )}

      {resetTarget && (
        <div
          className="bp-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="reset-pwd-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) setResetTarget(null);
          }}
        >
          <form className="bp-modal" onSubmit={(e) => void handleResetConfirm(e)}>
            <div className="bp-modal-head">
              <h3 id="reset-pwd-title">重置 {resetTarget.username} 的密码</h3>
              <button
                type="button"
                className="bp-modal-close"
                aria-label="关闭"
                onClick={() => setResetTarget(null)}
              >
                ×
              </button>
            </div>
            <p className="bp-modal-note">
              重置后旧密码将立即失效。默认为 <code>{DEFAULT_RESET_PASSWORD}</code>，也可自定义新密码。
            </p>
            <div className="bp-field">
              <label htmlFor="reset-password-input">新密码</label>
              <input
                id="reset-password-input"
                type="text"
                value={resetPasswordValue}
                onChange={(e) => setResetPasswordValue(e.target.value)}
                required
              />
            </div>
            {resetError && (
              <p className="bp-modal-error" role="alert">
                {resetError}
              </p>
            )}
            <div className="bp-modal-foot">
              <button type="button" className="bp-btn" onClick={() => setResetTarget(null)}>
                取消
              </button>
              <button type="submit" className="bp-btn primary" disabled={resetting}>
                {resetting ? '重置中…' : '确认重置'}
              </button>
            </div>
          </form>
        </div>
      )}

      {deleteTarget && (
        <div
          className="bp-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-user-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) setDeleteTarget(null);
          }}
        >
          <div className="bp-modal">
            <div className="bp-modal-head">
              <h3 id="delete-user-title">删除 {deleteTarget.username}</h3>
              <button
                type="button"
                className="bp-modal-close"
                aria-label="关闭"
                onClick={() => setDeleteTarget(null)}
              >
                ×
              </button>
            </div>
            <p className="bp-modal-note">
              确定要删除账号「{deleteTarget.username}」吗？该账号将无法继续登录，此操作不可撤销。
            </p>
            {deleteError && (
              <p className="bp-modal-error" role="alert">
                {deleteError}
              </p>
            )}
            <div className="bp-modal-foot">
              <button type="button" className="bp-btn" onClick={() => setDeleteTarget(null)}>
                取消
              </button>
              <button
                type="button"
                className="bp-btn danger-solid"
                disabled={deleting}
                onClick={() => void handleDeleteConfirm()}
              >
                {deleting ? '删除中…' : '确认删除'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
