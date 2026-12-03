import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider } from '../contexts/AuthContext';
import { AppRoutes } from '../App';

vi.mock('../pages/WorkHomePage', () => ({
  WorkHomePage: () => <div data-testid="mock-work-page">Mock Work Home Page</div>,
}));
vi.mock('../pages/WorkspacePage', () => ({
  WorkspacePage: () => <div data-testid="mock-agent-page">Mock Agent Page</div>,
}));
vi.mock('../pages/KbPage', () => ({
  KbPage: () => <div data-testid="mock-kb-page">Mock KB Page</div>,
}));
vi.mock('../pages/SchedulesPage', () => ({
  SchedulesPage: () => <div data-testid="mock-schedules-page">Mock Schedules Page</div>,
}));
vi.mock('../pages/UsersPage', () => ({
  UsersPage: () => <div data-testid="mock-users-page">Mock Users Page</div>,
}));

function mockAuthenticatedAdmin() {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
    const url = String(input);
    if (url === '/auth/me') {
      return new Response(
        JSON.stringify({
          id: 'u1',
          username: 'admin',
          is_admin: true,
          created_at: '2026-01-01T00:00:00Z',
          last_login_at: null,
        }),
        { status: 200, headers: { 'content-type': 'application/json' } },
      );
    }
    if (url.startsWith('/notifications')) {
      return new Response(JSON.stringify({ items: [], unread: 0 }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    }
    return new Response(JSON.stringify({}), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
  });
}

function renderRoute(initialEntry: string) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('AppRoutes', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('redirects /workspace.html?view=/ui/kb.html to KB page and rejects external views', async () => {
    mockAuthenticatedAdmin();
    const { unmount } = renderRoute('/workspace.html?view=%2Fui%2Fkb.html');
    expect(await screen.findByTestId('mock-kb-page')).toBeInTheDocument();
    unmount();

    renderRoute('/workspace.html?view=https%3A%2F%2Fevil.example');
    expect(await screen.findByTestId('mock-work-page')).toBeInTheDocument();
  });

  it('supports clean SPA routes, legacy .html routes, and redirects removed task workbench routes to /work', async () => {
    mockAuthenticatedAdmin();
    const cases: Array<[string, string]> = [
      ['/', 'mock-work-page'],
      ['/work', 'mock-work-page'],
      ['/agent', 'mock-agent-page'],
      ['/agent.html', 'mock-agent-page'],
      ['/tasks', 'mock-work-page'],
      ['/task_list.html', 'mock-work-page'],
      ['/create', 'mock-work-page'],
      ['/create_task.html', 'mock-work-page'],
      ['/kb', 'mock-kb-page'],
      ['/kb.html', 'mock-kb-page'],
      ['/schedules', 'mock-schedules-page'],
      ['/schedules.html', 'mock-schedules-page'],
      ['/users', 'mock-users-page'],
      ['/users.html', 'mock-users-page'],
    ];

    for (const [path, testId] of cases) {
      const { unmount } = renderRoute(path);
      expect(await screen.findByTestId(testId)).toBeInTheDocument();
      unmount();
    }
  });

  it('falls back unknown wildcard routes to WorkHomePage', async () => {
    mockAuthenticatedAdmin();
    renderRoute('/does-not-exist/foo');
    expect(await screen.findByTestId('mock-work-page')).toBeInTheDocument();
  });
});
