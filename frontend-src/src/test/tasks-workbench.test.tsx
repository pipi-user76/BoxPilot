import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { kbApi, tagsApi, tasksApi } from '../api';
import { TasksPage } from '../pages/TasksPage';
import type { TaskListResponse, TaskRecord } from '../types';

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return {
    ...actual,
    tasksApi: {
      ...actual.tasksApi,
      list: vi.fn(),
      get: vi.fn(),
      cancel: vi.fn(),
      retry: vi.fn(),
      batchDelete: vi.fn(),
      cleanup: vi.fn(),
      getChat: vi.fn(),
      sendChat: vi.fn(),
      previewArtifact: vi.fn(),
    },
    tagsApi: {
      ...actual.tagsApi,
      list: vi.fn(),
    },
    kbApi: {
      ...actual.kbApi,
      listTaskDocuments: vi.fn(),
      list: vi.fn(),
    },
  };
});

function makeTask(overrides: Partial<TaskRecord> = {}): TaskRecord {
  return {
    id: 'task-10000001',
    task_type: 'WEB_DIGEST',
    status: 'SUCCESS',
    params: { url: 'https://example.com' },
    result: { summary: { kind: 'web_digest', title: 'Example Guide', words: 420 } },
    error_code: null,
    error_message: null,
    attempt: 1,
    retry_of: null,
    owner_id: 'u1',
    dedupe_key: null,
    tags: ['工作'],
    deduplicated: false,
    created_at: '2026-04-01T10:00:00Z',
    started_at: '2026-04-01T10:00:01Z',
    finished_at: '2026-04-01T10:00:05Z',
    steps: [
      {
        id: 's1',
        task_id: 'task-10000001',
        step_index: 1,
        name: 'open_web_page',
        status: 'SUCCESS',
        output: 'ok',
        error_code: null,
        error_message: null,
        duration_ms: 120,
        started_at: '2026-04-01T10:00:01Z',
        finished_at: '2026-04-01T10:00:02Z',
      },
    ],
    artifacts: [],
    ...overrides,
  };
}

function renderTasksPage(initialEntry = '/task_list.html') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/task_list.html" element={<TasksPage />} />
        <Route path="/tasks" element={<TasksPage />} />
        <Route path="/create_task.html" element={<div>Create Page</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('TasksPage workbench', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(tagsApi.list).mockResolvedValue([]);
    vi.mocked(kbApi.listTaskDocuments).mockResolvedValue([]);
    vi.mocked(tasksApi.getChat).mockResolvedValue({
      messages: [],
      reply: null,
      available: true,
      degraded_reason: null,
    });
    vi.spyOn(window, 'confirm').mockReturnValue(true);
  });

  it('renders task list with separate execution status and WEB_ACCEPTANCE verdict badges', async () => {
    const inspectionTask = makeTask({
      id: 'insp-0001',
      task_type: 'WEB_ACCEPTANCE',
      status: 'SUCCESS',
      params: { url: 'https://shop.example.com', _batch_name: '回归批次A' },
      result: {
        summary: {
          report_version: 2,
          overall: 'FAIL',
          selected_checks: ['navigation', 'images'],
          counts: { PASS: 1, FAIL: 1, WARN: 0, ERROR: 0, NA: 0 },
          issues: [{ id: 'I-001', check: 'images', level: 'FAIL', message: '首屏图片破损' }],
        },
      },
    });
    const runningTask = makeTask({
      id: 'run-0002',
      task_type: 'REPO_CHECK',
      status: 'RUNNING',
      params: { repo_url: 'demo://python' },
      result: null,
    });

    const listResp: TaskListResponse = {
      items: [inspectionTask, runningTask],
      total: 2,
      page: 1,
      page_size: 20,
      pages: 1,
      counts: { total: 2, RUNNING: 1, SUCCESS: 1, FAILED: 0, CANCELLED: 0 },
    };
    vi.mocked(tasksApi.list).mockResolvedValue(listResp);

    renderTasksPage();

    await waitFor(() => {
      expect(screen.getByText(/shop\.example\.com/)).toBeInTheDocument();
    });
    // Execution status for WEB_ACCEPTANCE SUCCESS is "执行完成", strictly separate from verdict FAIL
    expect(screen.getByText('执行完成')).toBeInTheDocument();
    expect(screen.getByTestId('verdict-badge-insp-0001')).toHaveTextContent('FAIL · 未通过');
    expect(screen.getByText('运行中')).toBeInTheDocument();
  });

  it('supports status filtering and pagination', async () => {
    vi.mocked(tasksApi.list).mockResolvedValue({
      items: [makeTask({ id: 'page1-task' })],
      total: 25,
      page: 1,
      page_size: 20,
      pages: 2,
      counts: { total: 25, SUCCESS: 20, FAILED: 5 },
    });

    renderTasksPage();

    await waitFor(() => {
      expect(screen.getByText('第 1 / 2 页 · 共 25 项')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    await waitFor(() => {
      expect(tasksApi.list).toHaveBeenCalledWith(expect.objectContaining({ page: 2 }));
    });

    fireEvent.click(screen.getByRole('tab', { name: /失败/ }));
    await waitFor(() => {
      expect(tasksApi.list).toHaveBeenCalledWith(
        expect.objectContaining({ status: 'FAILED,TIMEOUT', page: 1 }),
      );
    });
  });

  it('ignores stale detail fetch response after closing detail panel with ×', async () => {
    const task = makeTask({ id: 'slow-task-1' });
    vi.mocked(tasksApi.list).mockResolvedValue({
      items: [task],
      total: 1,
      page: 1,
      page_size: 20,
      pages: 1,
      counts: { total: 1, SUCCESS: 1 },
    });

    let resolveGet!: (value: TaskRecord) => void;
    vi.mocked(tasksApi.get).mockImplementation(
      () =>
        new Promise<TaskRecord>((resolve) => {
          resolveGet = resolve;
        }),
    );

    renderTasksPage();

    await waitFor(() => {
      expect(screen.getByText(/Example Guide/)).toBeInTheDocument();
    });

    // Click task row to open detail panel while get() is still pending
    fireEvent.click(screen.getByText(/Example Guide/));
    expect(await screen.findByTestId('task-detail-panel')).toBeInTheDocument();

    // User closes detail panel before slow response arrives
    fireEvent.click(screen.getByRole('button', { name: '关闭详情' }));
    expect(screen.queryByTestId('task-detail-panel')).not.toBeInTheDocument();

    // Late response arrives — must NOT re-open detail panel
    resolveGet(task);
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByTestId('task-detail-panel')).not.toBeInTheDocument();
  });

  it('triggers cancel on RUNNING task, retry on FAILED task, and batch delete', async () => {
    const runningTask = makeTask({ id: 'run-1', status: 'RUNNING' });
    const failedTask = makeTask({ id: 'fail-2', status: 'FAILED' });
    const retriedTask = makeTask({ id: 'retry-3', status: 'PENDING', retry_of: 'fail-2' });

    vi.mocked(tasksApi.list).mockResolvedValue({
      items: [runningTask, failedTask],
      total: 2,
      page: 1,
      page_size: 20,
      pages: 1,
      counts: { total: 2, RUNNING: 1, FAILED: 1 },
    });
    vi.mocked(tasksApi.cancel).mockResolvedValue({ ...runningTask, status: 'CANCELLED' });
    vi.mocked(tasksApi.retry).mockResolvedValue(retriedTask);
    vi.mocked(tasksApi.get).mockResolvedValue(retriedTask);
    vi.mocked(tasksApi.batchDelete).mockResolvedValue({ deleted: 1, skipped: [] });

    renderTasksPage();

    await waitFor(() => {
      expect(screen.getByRole('button', { name: '取消' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: '取消' }));
    await waitFor(() => {
      expect(tasksApi.cancel).toHaveBeenCalledWith('run-1');
    });

    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    await waitFor(() => {
      expect(tasksApi.retry).toHaveBeenCalledWith('fail-2');
    });

    // Batch select + delete
    fireEvent.click(screen.getByRole('checkbox', { name: /选择任务 #fail-2/i }));
    fireEvent.click(screen.getByRole('button', { name: '批量删除' }));
    await waitFor(() => {
      expect(tasksApi.batchDelete).toHaveBeenCalledWith({ task_ids: ['fail-2'] });
    });
  });
});
