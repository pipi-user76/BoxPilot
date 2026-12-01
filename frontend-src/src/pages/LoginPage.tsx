import React, { useEffect, useRef, useState } from 'react';
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { ApiError, authApi } from '../api';
import { BotanicalCorners } from '../components/BotanicalCorners';
import { GalleryHeadingRing } from '../components/GalleryHeadingRing';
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

  const [modalOpen, setModalOpen] = useState(false);
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [needsAdmin, setNeedsAdmin] = useState(false);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const usernameInputRef = useRef<HTMLInputElement | null>(null);
  const triggerBtnRef = useRef<HTMLButtonElement | null>(null);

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

  useEffect(() => {
    if (!modalOpen) return;
    const timer = window.setTimeout(() => {
      usernameInputRef.current?.focus();
    }, 60);
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !submitting) {
        setModalOpen(false);
        setError('');
        triggerBtnRef.current?.focus();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [modalOpen, submitting]);

  if (!loading && user) {
    return <Navigate to={nextTarget} replace />;
  }

  const openModal = () => {
    setError('');
    setModalOpen(true);
  };

  const closeModal = () => {
    if (submitting) return;
    setModalOpen(false);
    setError('');
    triggerBtnRef.current?.focus();
  };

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
    <main className="login-page">
      <div
        className={`login-stage${modalOpen ? ' login-stage--blurred' : ''}`}
        aria-hidden={modalOpen}
      >
        <BotanicalCorners />

        <header className="login-hero">
          <div className="login-hero-heading">
            <h1 className="login-brand-title">Boxpilot</h1>
            <p className="login-brand-subtitle">
              网页整理验收、CSV 数据分析、代码仓库体检、知识库问答——沙箱隔离执行，结果可验可溯。
            </p>
          </div>
          <div className="login-hero-action">
            <button
              ref={triggerBtnRef}
              type="button"
              className="login-trigger-btn"
              onClick={openModal}
              aria-haspopup="dialog"
              aria-expanded={modalOpen}
            >
              登录
            </button>
          </div>
        </header>

        <section className="login-ring-stage" aria-label="Boxpilot 核心标语与动态环绕展示">
          <GalleryHeadingRing
            line1="Pilot sandboxed tasks"
            line2="with verifiable clarity."
            dimmed={modalOpen}
            className="login-ring-wrap"
          />
        </section>
      </div>

      {modalOpen && (
        <div
          className="login-modal-backdrop"
          onClick={(event) => {
            if (event.target === event.currentTarget) {
              closeModal();
            }
          }}
        >
          <section
            className="login-glass-card"
            role="dialog"
            aria-modal="true"
            aria-labelledby="login-dialog-title"
          >
            <button
              type="button"
              className="login-close-btn"
              onClick={closeModal}
              aria-label="关闭登录窗口"
              disabled={submitting}
            >
              ×
            </button>

            <p className="login-card-brand">Boxpilot</p>
            <h2 id="login-dialog-title" className="login-card-title">
              {mode === 'register' ? '创建管理员账号' : '账号登录'}
            </h2>

            <p className="login-error" role="alert">
              {error}
            </p>

            <form className="login-form" onSubmit={(e) => void handleSubmit(e)}>
              <label className="login-field">
                <span>{mode === 'register' ? '管理员用户名' : '用户名'}</span>
                <input
                  ref={usernameInputRef}
                  name="username"
                  autoComplete="username"
                  placeholder={mode === 'register' ? '请输入管理员用户名' : '请输入用户名'}
                  required
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                />
              </label>

              <label className="login-field">
                <span>{mode === 'register' ? '密码（至少 8 位）' : '密码'}</span>
                <input
                  name="password"
                  type="password"
                  autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
                  placeholder={mode === 'register' ? '请设置至少 8 位密码' : '请输入密码'}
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
          </section>
        </div>
      )}
    </main>
  );
};
