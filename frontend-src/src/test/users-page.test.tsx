import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider } from '../contexts/AuthContext';
import { UsersPage } from '../pages/UsersPage';
import type { UserRecord } from '../types';

const ADMIN_USER: UserRecord = {
  id: 'u-admin',
  username: 'admin',
  is_admin: true,
  created_at: '2026-01-01T00:00:00Z',
  last_login_at: '2026-05-01T08:00:00Z',
};

const MEMBER_USER: UserRecord = {
  id: 'u-bob',
  username: 'bob',
  is_admin: false,
  created_at: '2026-02-01T00:00:00Z',
  last_login_at: null,
};

function renderUsersPage() {
  return render(
    <MemoryRouter initialEntries={['/users.html']}>
      <AuthProvider>
        <Routes>
          <Route path="/users.html" element={<UsersPage />} />
          <Route path="/task_list.html" element={<div>Tasks Home</div>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('UsersPage', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('shows admin access guard for non-admin users without fetching /auth/users', async () => {
    const fetchedUrls: string[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      fetchedUrls.push(url);
      if (url === '/auth/me') {
        return new Response(JSON.stringify(MEMBER_USER), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });

    renderUsersPage();

    const guard = await screen.findByTestId('users-admin-guard');
    expect(guard).toHaveTextContent('仅管理员可访问账号管理');
    expect(fetchedUrls).toEqual(['/auth/me']);
  });

  it('lists users, creates a new user, resets password, and deletes a non-self user', async () => {
    const user = userEvent.setup();
    let users: UserRecord[] = [ADMIN_USER, MEMBER_USER];
    let resetPayload: { password: string } | null = null;

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || 'GET';
      if (url === '/auth/me') {
        return new Response(JSON.stringify(ADMIN_USER), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/auth/users' && method === 'GET') {
        return new Response(JSON.stringify(users), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/auth/users' && method === 'POST') {
        const body = JSON.parse(String(init?.body)) as {
          username: string;
          password: string;
          is_admin: boolean;
        };
        const created: UserRecord = {
          id: 'u-new',
          username: body.username,
          is_admin: body.is_admin,
          created_at: '2026-05-02T00:00:00Z',
          last_login_at: null,
        };
        users = [...users, created];
        return new Response(JSON.stringify(created), {
          status: 201,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/auth/users/u-bob/password' && method === 'POST') {
        resetPayload = JSON.parse(String(init?.body)) as { password: string };
        return new Response(null, { status: 204 });
      }
      if (url === '/auth/users/u-bob' && method === 'DELETE') {
        users = users.filter((u) => u.id !== 'u-bob');
        return new Response(null, { status: 204 });
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    renderUsersPage();

    await screen.findByTestId('user-row-admin');
    expect(screen.getByTestId('users-count')).toHaveTextContent('2 个账号');
    const adminRow = screen.getByTestId('user-row-admin');
    expect(within(adminRow).getByRole('button', { name: '删除' })).toBeDisabled();

    // Create new user
    await user.click(screen.getByRole('button', { name: '新建账号' }));
    await user.type(screen.getByLabelText('用户名'), 'charlie');
    await user.type(screen.getByLabelText('初始密码'), 'pass12345');
    await user.selectOptions(screen.getByLabelText('角色'), 'admin');
    await user.click(screen.getByRole('button', { name: '创建账号' }));

    expect(await screen.findByTestId('user-row-charlie')).toBeInTheDocument();
    expect(screen.getByTestId('users-count')).toHaveTextContent('3 个账号');

    // Reset bob's password
    const bobRow = screen.getByTestId('user-row-bob');
    await user.click(within(bobRow).getByRole('button', { name: '重置密码' }));
    const pwdInput = screen.getByLabelText('新密码');
    await user.clear(pwdInput);
    await user.type(pwdInput, 'newpass888');
    await user.click(screen.getByRole('button', { name: '确认重置' }));

    await waitFor(() => {
      expect(resetPayload).toEqual({ password: 'newpass888' });
    });
    expect(screen.getByRole('status')).toHaveTextContent('已将账号「bob」的密码重置');

    // Delete bob
    await user.click(within(screen.getByTestId('user-row-bob')).getByRole('button', { name: '删除' }));
    await user.click(screen.getByRole('button', { name: '确认删除' }));

    await waitFor(() => {
      expect(screen.queryByTestId('user-row-bob')).not.toBeInTheDocument();
      expect(screen.getByTestId('users-count')).toHaveTextContent('2 个账号');
    });
  });

  it('validates create inputs, surfaces 409 conflicts, and closes modals on Escape/backdrop', async () => {
    const user = userEvent.setup();
    const secondAdmin: UserRecord = {
      id: 'u-admin2',
      username: 'admin2',
      is_admin: true,
      created_at: '2026-03-01T00:00:00Z',
      last_login_at: null,
    };

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || 'GET';
      if (url === '/auth/me') {
        return new Response(JSON.stringify(ADMIN_USER), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/auth/users' && method === 'GET') {
        return new Response(JSON.stringify([ADMIN_USER, secondAdmin]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/auth/users' && method === 'POST') {
        return new Response(
          JSON.stringify({ detail: { code: 'USERNAME_TAKEN', message: '用户名已存在' } }),
          { status: 409, headers: { 'content-type': 'application/json' } },
        );
      }
      if (url === '/auth/users/u-admin2' && method === 'DELETE') {
        return new Response(
          JSON.stringify({ detail: { code: 'LAST_ADMIN', message: '至少需要保留一个管理员' } }),
          { status: 409, headers: { 'content-type': 'application/json' } },
        );
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    renderUsersPage();
    await screen.findByTestId('user-row-admin2');

    // Open create modal -> test client validation (short username, then short password)
    await user.click(screen.getByRole('button', { name: '新建账号' }));
    await user.type(screen.getByLabelText('用户名'), 'ab');
    await user.type(screen.getByLabelText('初始密码'), '12345678');
    await user.click(screen.getByRole('button', { name: '创建账号' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('3 到 32 位');

    await user.clear(screen.getByLabelText('用户名'));
    await user.type(screen.getByLabelText('用户名'), 'valid_user');
    await user.clear(screen.getByLabelText('初始密码'));
    await user.type(screen.getByLabelText('初始密码'), 'short');
    await user.click(screen.getByRole('button', { name: '创建账号' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('至少 8 位');

    // Server 409 USERNAME_TAKEN
    await user.clear(screen.getByLabelText('初始密码'));
    await user.type(screen.getByLabelText('初始密码'), 'validpass123');
    await user.click(screen.getByRole('button', { name: '创建账号' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('用户名已存在');

    // Close create modal with Escape
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    // Server 409 LAST_ADMIN on delete + close via backdrop click
    await user.click(within(screen.getByTestId('user-row-admin2')).getByRole('button', { name: '删除' }));
    await user.click(screen.getByRole('button', { name: '确认删除' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('至少需要保留一个管理员');

    fireEvent.click(screen.getByRole('dialog'));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });
});
