import React, { useEffect, useState } from 'react';
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { ApiError, authApi } from '../api';
import { useAuth } from '../contexts/AuthContext';
import '../styles/login.css';

export function sanitizeNextTarget(raw: string | null): string {
  if (!raw || !raw.startsWith('/ui/') || raw.startsWith('//')) {
    return '/task_list.html';
  }
  const stripped = raw.slice('/ui'.length);
  if (!stripped.startsWith('/') || stripped.startsWith('//')) {
    return '/task_list.html';
  }
  const pathname = stripped.split(/[?#]/, 1)[0].toLowerCase();
  if (pathname === '/login' || pathname === '/login.html' || pathname.startsWith('/login/')) {
    return '/task_list.html';
  }
  return stripped;
}

export const LoginPage: React.FC = () => {
  const { user, loading, login, register } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [needsAdmin, setNeedsAdmin] = useState(false);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const nextTarget = sanitizeNextTarget(searchParams.get('next'));

  useEffect(() => {
    if (user) return;
    let active = true;
    authApi
      .bootstrap()
      .then((res) => {
        if (active) setNeedsAdmin(Boolean(res.needs_admin));
      })
      .catch(() => {
        if (active) setNeedsAdmin(false);
      });
    return () => {
      active = false;
    };
  }, [user]);

  if (!loading && user) {
    return <Navigate to={nextTarget} replace />;
  }

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError('');
    setSubmitting(true);
    try {
      const trimmed = username.trim();
      if (mode === 'register') {
        await register({ username: trimmed, password });
      } else {
        await login({ username: trimmed, password });
      }
      navigate(nextTarget, { replace: true });
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else if (err instanceof Error) {
        setError(err.message);
      } else {
        setError('登录失败，请稍后重试');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="login-shell">
      <section className="login-visual">
        <h1 className="sr-only">BoxPilot 任务工作台</h1>
        <div className="login-visual-brand">
          <span className="login-mark-dot" />
          BOXPILOT
        </div>
        <div className="login-visual-center">
          <h2>AIO Sandbox 任务执行工作台</h2>
          <p>网页资料整理、多网页对比、CSV 数据分析、代码仓库体检与网页自动化验收一站式执行。</p>
        </div>
        <div className="login-visual-foot">
          <span>网页整理 · CSV 分析 · 仓库体检 · 页面验收</span>
        </div>
      </section>

      <section className="login-panel">
        <div className="login-card">
          <p className="login-mark">BOXPILOT</p>
          <h1>{mode === 'register' ? '创建管理员账号' : '登录'}</h1>
          <p className="login-error" role="alert">
            {error}
          </p>

          <form onSubmit={(e) => void handleSubmit(e)}>
            <label>
              {mode === 'register' ? '管理员用户名' : '用户名'}
              <input
                name="username"
                autoComplete="username"
                required
                value={username}
                onChange={(e) => setUsername(e.target.value)}
              />
            </label>
            <label>
              {mode === 'register' ? '密码（至少 8 位）' : '密码'}
              <input
                name="password"
                type="password"
                autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
                minLength={mode === 'register' ? 8 : undefined}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </label>
            <button type="submit" className="login-submit-btn" disabled={submitting}>
              {submitting
                ? '提交中…'
                : mode === 'register'
                  ? '创建管理员账号'
                  : '登录'}
            </button>
          </form>

          {needsAdmin && mode === 'login' && (
            <p className="login-hint">
              首次部署还没有账号？
              <button
                type="button"
                className="login-link-btn"
                onClick={() => {
                  setError('');
                  setMode('register');
                }}
              >
                创建管理员
              </button>
            </p>
          )}

          {mode === 'register' && (
            <p className="login-hint">
              已有账号？
              <button
                type="button"
                className="login-link-btn"
                onClick={() => {
                  setError('');
                  setMode('login');
                }}
              >
                返回登录
              </button>
            </p>
          )}
        </div>
      </section>
    </main>
  );
};
