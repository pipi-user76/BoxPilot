import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { NotificationsBell } from '../components/NotificationsBell';
import type { NotificationRecord } from '../types';

function makeNotification(overrides: Partial<NotificationRecord> = {}): NotificationRecord {
  return {
    id: 'n1',
    user_id: 'u1',
    task_id: 'task-101',
    task_type: 'WEB_DIGEST',
    kind: 'success',
    title: '网页资料整理已完成',
    body: 'https://example.com',
    created_at: '2026-05-01T10:00:00Z',
    read_at: null,
    ...overrides,
  };
}

function renderBell() {
  return render(
    <MemoryRouter initialEntries={['/schedules.html']}>
      <div data-testid="outside-area">Outside</div>
      <Routes>
        <Route path="/schedules.html" element={<NotificationsBell />} />
        <Route path="/agent" element={<div>Workspace Target</div>} />
        <Route path="/work" element={<div>Work Fallback Target</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('NotificationsBell', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('displays unread badge count and opens dropdown listing notifications', async () => {
    const user = userEvent.setup();
    const items = [
      makeNotification({ id: 'n1', title: '网页整理完成', read_at: null }),
      makeNotification({ id: 'n2', kind: 'error', title: '仓库体检失败', task_id: 'task-202', read_at: null }),
    ];

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith('/notifications?')) {
        return new Response(JSON.stringify({ items, unread: 2 }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });

    renderBell();

    const badge = await screen.findByTestId('notify-unread-badge');
    expect(badge).toHaveTextContent('2');

    await user.click(screen.getByRole('button', { name: /通知/ }));
    expect(await screen.findByRole('dialog', { name: '通知列表' })).toBeInTheDocument();
    expect(screen.getByText('网页整理完成')).toBeInTheDocument();
    expect(screen.getByText('仓库体检失败')).toBeInTheDocument();
    expect(screen.getByText('报错')).toBeInTheDocument();
  });

  it('marks a single notification read and navigates when clicked', async () => {
    const user = userEvent.setup();
    let unread = 1;
    let readAt: string | null = null;
    const markReadCalls: string[] = [];

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.startsWith('/notifications?')) {
        return new Response(
          JSON.stringify({
            items: [makeNotification({ id: 'n1', title: 'CSV 分析完成', read_at: readAt })],
            unread,
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
      }
      if (url === '/notifications/n1/read' && init?.method === 'POST') {
        markReadCalls.push(url);
        unread = 0;
        readAt = '2026-05-01T10:05:00Z';
        return new Response(null, { status: 204 });
      }
      if (url === '/workspaces/from-task' && init?.method === 'POST') {
        return new Response(JSON.stringify({ workspace_id: 'ws_notify_1', created: false }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });

    renderBell();

    await screen.findByTestId('notify-unread-badge');
    await user.click(screen.getByRole('button', { name: /通知/ }));

    await user.click(screen.getByRole('button', { name: '标记「CSV 分析完成」为已读' }));
    await waitFor(() => {
      expect(markReadCalls).toEqual(['/notifications/n1/read']);
      expect(screen.queryByTestId('notify-unread-badge')).not.toBeInTheDocument();
    });

    await user.click(screen.getByText('CSV 分析完成'));
    expect(await screen.findByText('Workspace Target')).toBeInTheDocument();
  });

  it('marks all notifications read and clears unread badge', async () => {
    const user = userEvent.setup();
    let unread = 2;
    let items = [
      makeNotification({ id: 'n1', title: '任务 A 完成', read_at: null }),
      makeNotification({ id: 'n2', title: '任务 B 完成', read_at: null }),
    ];
    let markAllCalled = false;

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.startsWith('/notifications?')) {
        return new Response(JSON.stringify({ items, unread }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/notifications/read-all' && init?.method === 'POST') {
        markAllCalled = true;
        unread = 0;
        items = items.map((item) => ({ ...item, read_at: '2026-05-01T11:00:00Z' }));
        return new Response(JSON.stringify({ updated: 2 }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });

    renderBell();

    await screen.findByTestId('notify-unread-badge');
    await user.click(screen.getByRole('button', { name: /通知/ }));
    await user.click(screen.getByRole('button', { name: '全部已读' }));

    await waitFor(() => {
      expect(markAllCalled).toBe(true);
      expect(screen.queryByTestId('notify-unread-badge')).not.toBeInTheDocument();
    });
  });

  it('caps badge text at 99+ and closes dropdown on Escape and outside click', async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith('/notifications?')) {
        return new Response(
          JSON.stringify({ items: [makeNotification()], unread: 128 }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });

    renderBell();

    const badge = await screen.findByTestId('notify-unread-badge');
    expect(badge).toHaveTextContent('99+');

    // Open and close with Escape
    await user.click(screen.getByRole('button', { name: /通知/ }));
    expect(await screen.findByRole('dialog', { name: '通知列表' })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: '通知列表' })).not.toBeInTheDocument();
    });

    // Open and close with outside click
    await user.click(screen.getByRole('button', { name: /通知/ }));
    expect(await screen.findByRole('dialog', { name: '通知列表' })).toBeInTheDocument();
    await user.click(screen.getByTestId('outside-area'));
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: '通知列表' })).not.toBeInTheDocument();
    });
  });

  it('rolls back optimistic single-item read state when markRead fails', async () => {
    const user = userEvent.setup();
    let listCalls = 0;
    const item = makeNotification({ id: 'n-fail', title: '需要回滚的通知', read_at: null });

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.startsWith('/notifications?')) {
        listCalls += 1;
        return new Response(JSON.stringify({ items: [item], unread: 1 }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/notifications/n-fail/read' && init?.method === 'POST') {
        return new Response(JSON.stringify({ detail: { message: '服务暂不可用' } }), {
          status: 500,
          headers: { 'content-type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });

    renderBell();

    await screen.findByTestId('notify-unread-badge');
    await user.click(screen.getByRole('button', { name: /通知/ }));
    const callsBefore = listCalls;

    await user.click(screen.getByRole('button', { name: '标记「需要回滚的通知」为已读' }));

    await waitFor(() => {
      expect(listCalls).toBeGreaterThan(callsBefore);
      expect(screen.getByTestId('notify-unread-badge')).toHaveTextContent('1');
      expect(screen.getByRole('button', { name: '标记「需要回滚的通知」为已读' })).toBeInTheDocument();
    });
  });
});
