import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider } from '../contexts/AuthContext';
import { ProtectedRoute } from '../components/ProtectedRoute';

const LoginLocationProbe: React.FC = () => {
  const loc = useLocation();
  return <div data-testid="login-probe">{`${loc.pathname}${loc.search}`}</div>;
};

function renderWithAuth(initialEntry: string, requireAdmin = false) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AuthProvider>
        <Routes>
          <Route path="/login.html" element={<LoginLocationProbe />} />
          <Route
            path="*"
            element={
              <ProtectedRoute requireAdmin={requireAdmin}>
                <div>受保护页面内容</div>
              </ProtectedRoute>
            }
          />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('ProtectedRoute', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('shows loading status while auth state is pending', () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => new Promise(() => {}));
    renderWithAuth('/task_list.html');
    expect(screen.getByRole('status')).toHaveTextContent('正在验证登录状态');
  });

  it('redirects unauthenticated plain home to /login.html without redundant next param', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response(null, { status: 401 }));
    renderWithAuth('/task_list.html');
    expect(await screen.findByTestId('login-probe')).toHaveTextContent('/login.html');
    expect(screen.getByTestId('login-probe').textContent).toBe('/login.html');
  });

  it('preserves query string when redirecting unauthenticated deep links to /login.html?next=...', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response(null, { status: 401 }));
    renderWithAuth('/task_list.html?task=t-42');
    expect(await screen.findByTestId('login-probe')).toHaveTextContent(
      `/login.html?next=${encodeURIComponent('/ui/task_list.html?task=t-42')}`,
    );
  });

  it('preserves query string on clean SPA routes when unauthenticated', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response(null, { status: 401 }));
    renderWithAuth('/tasks?type=WEB_DIGEST');
    expect(await screen.findByTestId('login-probe')).toHaveTextContent(
      `/login.html?next=${encodeURIComponent('/ui/tasks?type=WEB_DIGEST')}`,
    );
  });

  it('blocks non-admin users when requireAdmin is true and allows admins', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: 'u-member',
          username: 'bob',
          is_admin: false,
          created_at: '2026-01-01T00:00:00Z',
          last_login_at: null,
        }),
        { status: 200, headers: { 'content-type': 'application/json' } },
      ),
    );
    const { unmount } = renderWithAuth('/users.html', true);
    expect(await screen.findByText('权限不足')).toBeInTheDocument();
    expect(screen.queryByText('受保护页面内容')).not.toBeInTheDocument();
    unmount();

    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: 'u-admin',
          username: 'alice',
          is_admin: true,
          created_at: '2026-01-01T00:00:00Z',
          last_login_at: null,
        }),
        { status: 200, headers: { 'content-type': 'application/json' } },
      ),
    );
    renderWithAuth('/users.html', true);
    expect(await screen.findByText('受保护页面内容')).toBeInTheDocument();
  });
});
