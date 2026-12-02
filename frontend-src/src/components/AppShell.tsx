import React from 'react';
import { ConversationHistory } from './ConversationHistory';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';
import { NotificationsBell } from './NotificationsBell';

interface NavItem {
  to: string;
  label: string;
  matchPrefixes: string[];
  adminOnly?: boolean;
  icon: React.ReactNode;
}

const NAV_ITEMS: NavItem[] = [
  {
    to: '/task_list.html',
    label: '任务历史',
    matchPrefixes: ['/task_list.html', '/tasks', '/create_task.html', '/create', '/workspace.html'],
    icon: (
      <svg
        viewBox="0 0 24 24"
        width="18"
        height="18"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <rect x="3" y="4" width="18" height="16" rx="2.5" />
        <path d="M8 9h8M8 13h8M8 17h5" />
      </svg>
    ),
  },
  {
    to: '/work',
    label: '云端工作台',
    matchPrefixes: ['/work', '/agent'],
    icon: (
      <svg
        viewBox="0 0 24 24"
        width="18"
        height="18"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3z" />
        <path d="M12 12l8-4.5M12 12v9M12 12L4 7.5" />
      </svg>
    ),
  },
  {
    to: '/kb.html',
    label: '知识库',
    matchPrefixes: ['/kb.html', '/kb'],
    icon: (
      <svg
        viewBox="0 0 24 24"
        width="18"
        height="18"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
        <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
      </svg>
    ),
  },
  {
    to: '/schedules.html',
    label: '定时任务',
    matchPrefixes: ['/schedules.html', '/schedules'],
    icon: (
      <svg
        viewBox="0 0 24 24"
        width="18"
        height="18"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2.5" />
      </svg>
    ),
  },
  {
    to: '/users.html',
    label: '账号管理',
    matchPrefixes: ['/users.html', '/users'],
    adminOnly: true,
    icon: (
      <svg
        viewBox="0 0 24 24"
        width="18"
        height="18"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
        <circle cx="9" cy="7" r="4" />
        <path d="M22 21v-2a4 4 0 0 0-3-3.87" />
        <path d="M16 3.13a4 4 0 0 1 0 7.75" />
      </svg>
    ),
  },
];

function resolveTitle(pathname: string): string {
  if (pathname.startsWith('/agent') || pathname === '/work' || pathname === '/') return '工作台';
  if (pathname.startsWith('/kb')) return '知识库';
  if (pathname.startsWith('/schedules')) return '定时任务';
  if (pathname.startsWith('/users')) return '账号管理';
  if (
    pathname.startsWith('/create_task') ||
    pathname === '/create' ||
    pathname.startsWith('/create/')
  ) {
    return '新建任务';
  }
  return '任务工作台';
}

export const AppShell: React.FC = () => {
  const { user, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();

  const handleLogout = async () => {
    await logout();
    navigate('/login.html', { replace: true });
  };

  const visibleItems = NAV_ITEMS.filter((item) => item.to !== '/task_list.html' && (!item.adminOnly || user?.is_admin)).sort((a, b) => Number(b.to === '/work') - Number(a.to === '/work'));

  return (
    <div className="bp-shell">
      <aside className="bp-rail" aria-label="主导航">
        <NavLink to="/work" className="bp-rail-brand" title="Boxpilot">
          <span className="bp-rail-emblem" aria-hidden="true">
            <svg viewBox="0 0 28 28" width="22" height="22" fill="none">
              <path
                d="M14 3.5L22.5 8.4V18.2L14 23.1L5.5 18.2V8.4L14 3.5Z"
                stroke="currentColor"
                strokeWidth="1.65"
                strokeLinejoin="round"
              />
              <path
                d="M14 13.3L22.5 8.4M14 13.3L5.5 8.4M14 13.3V23.1"
                stroke="currentColor"
                strokeWidth="1.45"
                strokeLinecap="round"
                opacity="0.72"
              />
              <circle cx="14" cy="13.3" r="2.1" fill="currentColor" />
            </svg>
          </span>
          <span className="bp-rail-brand-text">Boxpilot</span>
        </NavLink>

        <div className="bp-rail-divider" aria-hidden="true" />

        <nav className="bp-rail-nav">
          {visibleItems.map((item) => {
            const isActive = item.matchPrefixes.some((prefix) =>
              location.pathname.startsWith(prefix),
            );
            return (
              <NavLink
                key={item.to}
                to={item.to}
                title={item.label}
                aria-label={item.label}
                className={`bp-rail-link ${isActive ? 'is-active' : ''}`}
              >
                <span className="bp-rail-link-icon">{item.icon}</span>
                <span className="bp-rail-link-label">{item.label}</span>
              </NavLink>
            );
          })}
        </nav>
        {user && <ConversationHistory />}
      </aside>

      <div className="bp-main-col">
        <header className="bp-topbar">
          <h1 className="bp-topbar-title">{resolveTitle(location.pathname)}</h1>
          <div className="bp-topbar-actions">
            <NotificationsBell />
            {user && (
              <span className="bp-user-chip" title={user.is_admin ? '管理员' : '普通用户'}>
                {user.username}
                {user.is_admin ? ' · 管理员' : ''}
              </span>
            )}
            <button type="button" className="bp-logout-btn" onClick={() => void handleLogout()}>
              退出登录
            </button>
          </div>
        </header>

        <main className="bp-workspace-body">
          <Outlet />
        </main>
      </div>
    </div>
  );
};
