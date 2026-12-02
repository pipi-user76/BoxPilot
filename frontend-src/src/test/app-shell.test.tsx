import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider } from '../contexts/AuthContext';
import { AppShell } from '../components/AppShell';

function mockAuthFetch(user: { id: string; username: string; is_admin: boolean }) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
    const url = String(input);
    if (url === '/auth/me') {
      return new Response(
        JSON.stringify({
          ...user,
          created_at: '2026-01-01T00:00:00Z',
          last_login_at: null,
        }),
        { status: 200, headers: { 'content-type': 'application/json' } },
      );
    }
    if (url.startsWith('/workspaces')) {
      return new Response(JSON.stringify([{ id: 'ws_recent', name: '最近的数据分析' }]), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    }
    if (url.startsWith('/notifications')) {
      return new Response(JSON.stringify({ items: [], unread: 0 }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    }
    if (url === '/auth/logout') {
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    }
    throw new Error(`Unexpected fetch: ${url}`);
  });
}

function renderShell(initialEntry: string) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AuthProvider>
        <Routes>
          <Route path="/login.html" element={<div>Login Page Reached</div>} />
          <Route element={<AppShell />}>
            <Route path="/task_list.html" element={<div>Tasks Body</div>} />
            <Route path="/create" element={<div>Create Body</div>} />
            <Route path="/create_task.html" element={<div>Create Legacy Body</div>} />
            <Route path="/kb.html" element={<div>KB Body</div>} />
            <Route path="/schedules.html" element={<div>Schedules Body</div>} />
            <Route path="/users.html" element={<div>Users Body</div>} />
          </Route>
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('AppShell', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('hides admin nav for regular members and shows it for admins', async () => {
    mockAuthFetch({ id: 'u2', username: 'bob', is_admin: false });
    const { unmount } = renderShell('/task_list.html');

    expect(await screen.findByText('bob')).toBeInTheDocument();
    expect(screen.getByText('Boxpilot')).toBeInTheDocument();
    expect(await screen.findByRole('link', { name: '最近的数据分析' })).toHaveAttribute('href', '/agent?workspace=ws_recent');
    expect(screen.queryByRole('link', { name: '任务历史' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: '云端工作台' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '知识库' })).toHaveTextContent('知识库');
    expect(screen.getByRole('link', { name: '定时任务' })).toHaveTextContent('定时任务');
    expect(screen.queryByRole('link', { name: '账号管理' })).not.toBeInTheDocument();
    unmount();

    mockAuthFetch({ id: 'u1', username: 'alice', is_admin: true });
    renderShell('/users.html');

    expect(await screen.findByText('alice · 管理员')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '账号管理' })).toHaveClass('is-active');
    expect(screen.getByRole('heading', { name: '账号管理' })).toBeInTheDocument();
  });

  it('highlights Tasks rail link and renders "新建任务" title on clean /create path', async () => {
    mockAuthFetch({ id: 'u1', username: 'alice', is_admin: true });
    renderShell('/create');

    expect(await screen.findByText('Create Body')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '新建任务' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: '任务历史' })).not.toBeInTheDocument();
  });

  it('logs out and redirects to /login.html', async () => {
    const user = userEvent.setup();
    const fetchMock = mockAuthFetch({ id: 'u1', username: 'alice', is_admin: true });
    renderShell('/kb.html');

    expect(await screen.findByRole('heading', { name: '知识库' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '退出登录' }));

    await waitFor(() => {
      expect(screen.getByText('Login Page Reached')).toBeInTheDocument();
    });
    expect(fetchMock).toHaveBeenCalledWith(
      '/auth/logout',
      expect.objectContaining({ method: 'POST' }),
    );
  });
});
