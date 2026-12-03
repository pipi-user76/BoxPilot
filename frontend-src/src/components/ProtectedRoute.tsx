import React from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';

export interface ProtectedRouteProps {
  children: React.ReactNode;
  requireAdmin?: boolean;
}

export const ProtectedRoute: React.FC<ProtectedRouteProps> = ({
  children,
  requireAdmin = false,
}) => {
  const { user, loading } = useAuth();
  const location = useLocation();

  if (loading) {
    return (
      <div className="bp-placeholder-page" role="status" aria-live="polite">
        <p>正在验证登录状态…</p>
      </div>
    );
  }

  if (!user) {
    const currentPath = `/ui${location.pathname}${location.search}${location.hash}`;
    const isPlainHome =
      (location.pathname === '/work' || location.pathname === '/' || location.pathname === '/task_list.html') &&
      !location.search &&
      !location.hash;
    const target = isPlainHome
      ? '/login.html'
      : `/login.html?next=${encodeURIComponent(currentPath)}`;
    return <Navigate to={target} replace />;
  }

  if (requireAdmin && !user.is_admin) {
    return (
      <div className="bp-placeholder-page">
        <div className="bp-placeholder-card">
          <h2>权限不足</h2>
          <p>只有管理员可以访问此页面。</p>
        </div>
      </div>
    );
  }

  return <>{children}</>;
};
