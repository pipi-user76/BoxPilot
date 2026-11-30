import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { tagsApi, tasksApi } from '../api';
import { CreateTaskPage } from '../pages/CreateTaskPage';
import type { TaskRecord } from '../types';

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return {
    ...actual,
    tasksApi: {
      ...actual.tasksApi,
      create: vi.fn(),
      createBatch: vi.fn(),
      createCsv: vi.fn(),
    },
    tagsApi: {
      ...actual.tagsApi,
      putTaskTags: vi.fn(),
    },
  };
});

function stubTask(id: string, task_type: TaskRecord['task_type']): TaskRecord {
  return {
    id,
    task_type,
    status: 'PENDING',
    params: {},
    result: null,
    error_code: null,
    error_message: null,
    attempt: 1,
    retry_of: null,
    owner_id: 'u1',
    dedupe_key: null,
    tags: [],
    deduplicated: false,
    created_at: '2026-04-01T10:00:00Z',
    started_at: null,
    finished_at: null,
    steps: [],
    artifacts: [],
  };
}

function renderCreatePage(initialEntry = '/create_task.html') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/create_task.html" element={<CreateTaskPage />} />
        <Route path="/task_list.html" element={<div data-testid="navigated-list">Task List</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('CreateTaskPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(tagsApi.putTaskTags).mockResolvedValue([]);
  });

  it('submits WEB_DIGEST single task with reading goal and tags', async () => {
    vi.mocked(tasksApi.create).mockResolvedValue(stubTask('digest-1', 'WEB_DIGEST'));

    renderCreatePage('/create_task.html?type=WEB_DIGEST');

    fireEvent.change(screen.getByPlaceholderText('https://example.com'), {
      target: { value: 'https://docs.example.com/guide' },
    });
    fireEvent.change(screen.getByLabelText('阅读目标'), {
      target: { value: 'notes' },
    });
    fireEvent.click(screen.getByRole('button', { name: '学习' }));
    fireEvent.click(screen.getByRole('button', { name: '提交任务' }));

    await waitFor(() => {
      expect(tasksApi.create).toHaveBeenCalledWith({
        task_type: 'WEB_DIGEST',
        params: {
          url: 'https://docs.example.com/guide',
          goal: 'notes',
        },
      });
    });
    expect(tagsApi.putTaskTags).toHaveBeenCalledWith('digest-1', ['学习']);
    expect(await screen.findByTestId('navigated-list')).toBeInTheDocument();
  });

  it('submits WEB_DIGEST batch mode via createBatch', async () => {
    vi.mocked(tasksApi.createBatch).mockResolvedValue({
      batch_id: 'batch-xyz',
      batch_name: '每日订阅',
      created: 2,
      deduplicated: 0,
      items: [
        { target: 'https://a.example.com', task_id: 't1', deduplicated: false, error: null },
        { target: 'https://b.example.com', task_id: 't2', deduplicated: false, error: null },
      ],
    });

    renderCreatePage('/create_task.html?type=WEB_DIGEST');

    fireEvent.click(screen.getByRole('button', { name: /批量订阅多个地址/ }));
    fireEvent.change(screen.getByPlaceholderText(/example\.com\/a/), {
      target: { value: 'https://a.example.com\nhttps://b.example.com' },
    });
    fireEvent.change(screen.getByPlaceholderText('例如：每周巡检'), {
      target: { value: '每日订阅' },
    });
    fireEvent.click(screen.getByRole('button', { name: '提交任务' }));

    await waitFor(() => {
      expect(tasksApi.createBatch).toHaveBeenCalledWith({
        task_type: 'WEB_DIGEST',
        targets: ['https://a.example.com', 'https://b.example.com'],
        batch_name: '每日订阅',
      });
    });
  });

  it('validates and uploads CSV files for CSV_ANALYSIS', async () => {
    vi.mocked(tasksApi.createCsv).mockResolvedValue(stubTask('csv-1', 'CSV_ANALYSIS'));

    renderCreatePage('/create_task.html?type=CSV_ANALYSIS');

    // Submit without files -> shows error
    fireEvent.click(screen.getByRole('button', { name: '提交任务' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('请选择要分析的 CSV 文件');

    const csvFile = new File(['a,b\n1,2\n'], 'sales.csv', { type: 'text/csv' });
    const fileInput = screen.getByLabelText('上传 CSV 文件');
    fireEvent.change(fileInput, { target: { files: [csvFile] } });

    expect(screen.getByText('sales.csv')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '提交任务' }));
    await waitFor(() => {
      expect(tasksApi.createCsv).toHaveBeenCalledWith([csvFile]);
    });
  });

  it('supports offline demo://python preset and test command for REPO_CHECK', async () => {
    vi.mocked(tasksApi.create).mockResolvedValue(stubTask('repo-1', 'REPO_CHECK'));

    renderCreatePage('/create_task.html?type=REPO_CHECK');

    fireEvent.click(screen.getByRole('button', { name: /demo:\/\/python/ }));
    fireEvent.change(screen.getByLabelText('预设测试命令'), {
      target: { value: 'pytest' },
    });
    fireEvent.click(screen.getByRole('button', { name: '提交任务' }));

    await waitFor(() => {
      expect(tasksApi.create).toHaveBeenCalledWith({
        task_type: 'REPO_CHECK',
        params: {
          repo_url: 'demo://python',
          test_command: 'pytest',
        },
      });
    });
  });

  it('validates title check and submits WEB_ACCEPTANCE with selected checks and options', async () => {
    vi.mocked(tasksApi.create).mockResolvedValue(stubTask('insp-1', 'WEB_ACCEPTANCE'));

    renderCreatePage('/create_task.html?type=WEB_ACCEPTANCE');

    fireEvent.change(screen.getByPlaceholderText('https://example.com'), {
      target: { value: 'https://landing.example.com' },
    });
    // Enable title check without expected_title -> validation error
    fireEvent.click(screen.getByLabelText('页面标题检查'));
    fireEvent.click(screen.getByRole('button', { name: '开始检查' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('请填写预期标题');

    // Fill expected_title and submit
    fireEvent.change(screen.getByPlaceholderText('选择标题检查后必填'), {
      target: { value: 'Landing Home' },
    });
    fireEvent.click(screen.getByRole('button', { name: '开始检查' }));

    await waitFor(() => {
      expect(tasksApi.create).toHaveBeenCalledWith({
        task_type: 'WEB_ACCEPTANCE',
        params: expect.objectContaining({
          url: 'https://landing.example.com',
          checks: ['navigation', 'content', 'images', 'title'],
          expected_title: 'Landing Home',
        }),
      });
    });
  });
});
