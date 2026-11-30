import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider } from '../contexts/AuthContext';
import { LoginPage, sanitizeNextTarget } from '../pages/LoginPage';

function renderLogin(initialEntry = '/login.html') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AuthProvider>
        <Routes>
          <Route path="/login.html" element={<LoginPage />} />
          <Route path="/task_list.html" element={<div>Tasks Destination</div>} />
          <Route path="/kb.html" element={<div>KB Destination</div>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('LoginPage', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('logs in and redirects to sanitized next URL', async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/auth/me') {
        return new Response(JSON.stringify({ detail: { message: '请先登录' } }), {
          status: 401,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/auth/bootstrap') {
        return new Response(JSON.stringify({ needs_admin: false }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/auth/login') {
        return new Response(
          JSON.stringify({
            user: { id: 'u1', username: 'alice', is_admin: true, created_at: '2026-01-01T00:00:00Z', last_login_at: null },
            expires_at: '2026-01-02T00:00:00Z',
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });

    renderLogin('/login.html?next=%2Fui%2Fkb.html');

    await user.type(screen.getByLabelText('用户名'), 'alice');
    await user.type(screen.getByLabelText('密码'), 'secret123');
    await user.click(screen.getByRole('button', { name: '登录' }));

    expect(await screen.findByText('KB Destination')).toBeInTheDocument();
  });

  it('shows server error message on failed login', async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/auth/me') {
        return new Response(null, { status: 401 });
      }
      if (url === '/auth/bootstrap') {
        return new Response(JSON.stringify({ needs_admin: false }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/auth/login') {
        return new Response(
          JSON.stringify({ detail: { code: 'INVALID_CREDENTIALS', message: '用户名或密码不正确' } }),
          { status: 401, headers: { 'content-type': 'application/json' } },
        );
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });

    renderLogin();

    await user.type(screen.getByLabelText('用户名'), 'alice');
    await user.type(screen.getByLabelText('密码'), 'wrongpass');
    await user.click(screen.getByRole('button', { name: '登录' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('用户名或密码不正确');
  });

  it('shows bootstrap admin registration when needs_admin is true', async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/auth/me') {
        return new Response(null, { status: 401 });
      }
      if (url === '/auth/bootstrap') {
        return new Response(JSON.stringify({ needs_admin: true }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/auth/register') {
        return new Response(
          JSON.stringify({
            user: { id: 'u1', username: 'admin', is_admin: true, created_at: '2026-01-01T00:00:00Z', last_login_at: null },
            expires_at: '2026-01-02T00:00:00Z',
          }),
          { status: 201, headers: { 'content-type': 'application/json' } },
        );
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });

    renderLogin();

    const createAdminBtn = await screen.findByRole('button', { name: '创建管理员' });
    await user.click(createAdminBtn);

    expect(screen.getByRole('heading', { name: '创建管理员账号' })).toBeInTheDocument();
    await user.type(screen.getByLabelText('管理员用户名'), 'admin');
    await user.type(screen.getByLabelText('密码（至少 8 位）'), 'admin12345');
    await user.click(screen.getByRole('button', { name: '创建管理员账号' }));

    await waitFor(() => {
      expect(screen.getByText('Tasks Destination')).toBeInTheDocument();
    });
  });

  it('rejects /ui/login* and external URLs in sanitizeNextTarget while preserving valid deep links', () => {
    expect(sanitizeNextTarget('/ui/login.html')).toBe('/task_list.html');
    expect(sanitizeNextTarget('/ui/login?foo=1')).toBe('/task_list.html');
    expect(sanitizeNextTarget('/ui/login/callback')).toBe('/task_list.html');
    expect(sanitizeNextTarget('https://evil.example/ui/kb.html')).toBe('/task_list.html');
    expect(sanitizeNextTarget('//evil.example/ui/kb.html')).toBe('/task_list.html');
    expect(sanitizeNextTarget('/ui/task_list.html?task=t-1')).toBe('/task_list.html?task=t-1');
    expect(sanitizeNextTarget('/ui/kb.html')).toBe('/kb.html');
  });

  it('redirects away immediately when user is already authenticated', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/auth/me') {
        return new Response(
          JSON.stringify({
            id: 'u1',
            username: 'alice',
            is_admin: true,
            created_at: '2026-01-01T00:00:00Z',
            last_login_at: null,
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });

    renderLogin('/login.html?next=%2Fui%2Fkb.html');
    expect(await screen.findByText('KB Destination')).toBeInTheDocument();
  });
});
