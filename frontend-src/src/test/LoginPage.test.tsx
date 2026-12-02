import { render, screen, waitFor, within } from '@testing-library/react';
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
          <Route path="/work" element={<div>Tasks Destination</div>} />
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

  it('renders hero title, slogan ring, and toggles blurred glassmorphism login modal', async () => {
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
      throw new Error(`Unexpected fetch: ${url}`);
    });

    const { container } = renderLogin();

    expect(screen.getByRole('heading', { name: 'Boxpilot' })).toBeInTheDocument();
    expect(
      screen.getByText(
        '网页整理验收、CSV 数据分析、代码仓库体检、知识库问答——沙箱隔离执行，结果可验可溯。',
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Pilot sandboxed tasks with verifiable clarity.'),
    ).toBeInTheDocument();
    expect(container.querySelectorAll('.login-botanical')).toHaveLength(2);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(container.querySelector('.login-stage--blurred')).toBeNull();

    await user.click(screen.getByRole('button', { name: '登录' }));

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(container.querySelector('.login-stage--blurred')).not.toBeNull();

    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(container.querySelector('.login-stage--blurred')).toBeNull();
  });

  it('logs in through the glass modal and redirects to sanitized next URL', async () => {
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
            user: {
              id: 'u1',
              username: 'alice',
              is_admin: true,
              created_at: '2026-01-01T00:00:00Z',
              last_login_at: null,
            },
            expires_at: '2026-01-02T00:00:00Z',
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });

    renderLogin('/login.html?next=%2Fui%2Fkb.html');

    await user.click(screen.getByRole('button', { name: '登录' }));
    const dialog = screen.getByRole('dialog');

    await user.type(within(dialog).getByLabelText('用户名'), 'alice');
    await user.type(within(dialog).getByLabelText('密码'), 'secret123');
    await user.click(within(dialog).getByRole('button', { name: '登录' }));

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

    await user.click(screen.getByRole('button', { name: '登录' }));
    const dialog = screen.getByRole('dialog');

    await user.type(within(dialog).getByLabelText('用户名'), 'alice');
    await user.type(within(dialog).getByLabelText('密码'), 'wrongpass');
    await user.click(within(dialog).getByRole('button', { name: '登录' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('用户名或密码不正确');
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
            user: {
              id: 'u1',
              username: 'admin',
              is_admin: true,
              created_at: '2026-01-01T00:00:00Z',
              last_login_at: null,
            },
            expires_at: '2026-01-02T00:00:00Z',
          }),
          { status: 201, headers: { 'content-type': 'application/json' } },
        );
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });

    renderLogin();

    await user.click(screen.getByRole('button', { name: '登录' }));
    const dialog = screen.getByRole('dialog');

    const createAdminBtn = await within(dialog).findByRole('button', { name: '创建管理员' });
    await user.click(createAdminBtn);

    expect(within(dialog).getByRole('heading', { name: '创建管理员账号' })).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText('管理员用户名'), 'admin');
    await user.type(within(dialog).getByLabelText('密码（至少 8 位）'), 'admin12345');
    await user.click(within(dialog).getByRole('button', { name: '创建管理员账号' }));

    await waitFor(() => {
      expect(screen.getByText('Tasks Destination')).toBeInTheDocument();
    });
  });

  it('rejects /ui/login* and external URLs in sanitizeNextTarget while preserving valid deep links', () => {
    expect(sanitizeNextTarget('/ui/login.html')).toBe('/work');
    expect(sanitizeNextTarget('/ui/login?foo=1')).toBe('/work');
    expect(sanitizeNextTarget('/ui/login/callback')).toBe('/work');
    expect(sanitizeNextTarget('https://evil.example/ui/kb.html')).toBe('/work');
    expect(sanitizeNextTarget('//evil.example/ui/kb.html')).toBe('/work');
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
