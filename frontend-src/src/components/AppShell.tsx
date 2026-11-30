import React from 'react';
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
    label: '任务工作台',
    matchPrefixes: ['/task_list.html', '/tasks', '/create_task.html', '/create', '/workspace.html'],
    icon: (
      <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8">
        <rect x="3" y="4" width="18" height="16" rx="2" />
        <path d="M8 9h8M8 13h8M8 17h5" />
      </svg>
    ),
  },
  {
    to: '/kb.html',
    label: '知识库',
    matchPrefixes: ['/kb.html', '/kb'],
    icon: (
      <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8">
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
      <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8">
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 3" />
      </svg>
    ),
  },
  {
    to: '/users.html',
    label: '账号管理',
    matchPrefixes: ['/users.html', '/users'],
    adminOnly: true,
    icon: (
      <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8">
        <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
        <circle cx="9" cy="7" r="4" />
        <path d="M22 21v-2a4 4 0 0 0-3-3.87" />
        <path d="M16 3.13a4 4 0 0 1 0 7.75" />
      </svg>
    ),
  },
];

function resolveTitle(pathname: string): string {
  if (pathname.startsWith('/kb')) return '知识库';
  if (pathname.startsWith('/schedules')) return '定时任务';
  if (pathname.startsWith('/users')) return '账号管理';
  if (pathname.startsWith('/create_task') || pathname === '/create' || pathname.startsWith('/create/')) {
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

  const visibleItems = NAV_ITEMS.filter((item) => !item.adminOnly || user?.is_admin);

  return (
    <div className="bp-shell">
      <aside className="bp-rail" aria-label="主导航">
        <div className="bp-rail-mark" title="BoxPilot">
          BP
        </div>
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
                {item.icon}
              </NavLink>
            );
          })}
        </nav>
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
