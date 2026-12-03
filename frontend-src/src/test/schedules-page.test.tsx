import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider } from '../contexts/AuthContext';
import { formatCronRule, validateCron } from '../features/schedules/cron';
import { SchedulesPage } from '../pages/SchedulesPage';
import type { ScheduleRecord, TaskRecord, UserRecord } from '../types';

function makeSchedule(overrides: Partial<ScheduleRecord> = {}): ScheduleRecord {
  return {
    id: 'sched-1',
    name: '每日首页摘要',
    task_type: 'WEB_DIGEST',
    params: { url: 'https://example.com' },
    cron: '0 8 * * *',
    enabled: true,
    owner_id: 'u1',
    next_run_at: '2026-05-02T08:00:00Z',
    last_run_at: '2026-05-01T08:00:00Z',
    last_task_id: 'task-1',
    created_at: '2026-04-01T00:00:00Z',
    ...overrides,
  };
}

function makeTask(overrides: Partial<TaskRecord> = {}): TaskRecord {
  return {
    id: 'task-1',
    task_type: 'WEB_DIGEST',
    status: 'SUCCESS',
    params: { url: 'https://example.com' },
    result: null,
    error_code: null,
    error_message: null,
    attempt: 1,
    retry_of: null,
    owner_id: 'u1',
    dedupe_key: null,
    tags: [],
    deduplicated: false,
    created_at: '2026-05-01T08:00:00Z',
    started_at: '2026-05-01T08:00:01Z',
    finished_at: '2026-05-01T08:00:10Z',
    steps: [
      {
        id: 's1',
        task_id: 'task-1',
        step_index: 1,
        name: 'fetch',
        status: 'SUCCESS',
        output: null,
        error_code: null,
        error_message: null,
        duration_ms: 120,
        started_at: '2026-05-01T08:00:01Z',
        finished_at: '2026-05-01T08:00:02Z',
      },
    ],
    artifacts: [],
    ...overrides,
  };
}

function renderSchedules(withAuth = false) {
  const routes = (
    <Routes>
      <Route path="/schedules.html" element={<SchedulesPage />} />
      <Route path="/agent" element={<div>Workspace Detail Redirect</div>} />
    </Routes>
  );
  return render(
    <MemoryRouter initialEntries={['/schedules.html']}>
      {withAuth ? <AuthProvider>{routes}</AuthProvider> : routes}
    </MemoryRouter>,
  );
}

describe('SchedulesPage & cron helpers', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('validates 5-field cron expressions and formats rules', () => {
    expect(validateCron('0 9 * * *')).toBeNull();
    expect(validateCron('*/15 9-18 * * 1-5')).toBeNull();
    expect(validateCron('0 9 * *')).toContain('5 段格式');
    expect(validateCron('99 9 * * *')).toContain('分钟字段');
    expect(formatCronRule('0 8 * * *')).toBe('每天 08:00');
    expect(formatCronRule('*/15 * * * *')).toBe('每 15 分钟');
  });

  it('supports listing, toggling, editing, deleting, and viewing history', async () => {
    const user = userEvent.setup();
    let schedules: ScheduleRecord[] = [makeSchedule()];
    const runsBySchedule: Record<string, TaskRecord[]> = {
      'sched-1': [makeTask()],
    };

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || 'GET';
      if (url === '/schedules' && method === 'GET') {
        return new Response(JSON.stringify(schedules), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.startsWith('/schedules/sched-1/runs')) {
        return new Response(JSON.stringify(runsBySchedule['sched-1']), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/schedules/sched-1' && method === 'PATCH') {
        const body = JSON.parse(String(init?.body)) as { enabled: boolean };
        schedules = schedules.map((s) => (s.id === 'sched-1' ? { ...s, enabled: body.enabled } : s));
        return new Response(JSON.stringify(schedules[0]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/schedules/sched-1' && method === 'PUT') {
        const body = JSON.parse(String(init?.body)) as { name: string; cron: string };
        schedules = schedules.map((s) =>
          s.id === 'sched-1' ? { ...s, name: body.name, cron: body.cron } : s,
        );
        return new Response(JSON.stringify(schedules[0]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/schedules/sched-1' && method === 'DELETE') {
        schedules = [];
        return new Response(null, { status: 204 });
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    renderSchedules();

    const row = await screen.findByTestId('schedule-row-sched-1');
    expect(row).toHaveTextContent('每日首页摘要');
    expect(row).toHaveTextContent('每天 08:00');
    expect(row).toHaveTextContent('成功');

    // View history & close with Escape
    await user.click(within(row).getByRole('button', { name: '历史' }));
    const historyList = await screen.findByTestId('schedule-history-list');
    expect(historyList).toHaveTextContent('1 个步骤');
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.queryByTestId('schedule-history-list')).not.toBeInTheDocument();
    });

    // Toggle pause
    await user.click(within(screen.getByTestId('schedule-row-sched-1')).getByRole('button', { name: '暂停' }));
    await waitFor(() => {
      expect(screen.getByTestId('schedule-row-sched-1')).toHaveTextContent('已暂停');
    });

    // Edit name and custom cron with validation check
    await user.click(within(screen.getByTestId('schedule-row-sched-1')).getByRole('button', { name: '编辑' }));
    const nameInput = screen.getByLabelText('任务名称');
    await user.clear(nameInput);
    await user.type(nameInput, '每日官网巡检');
    await user.selectOptions(screen.getByLabelText('执行频率（5 段 Cron）'), 'custom');
    const customInput = screen.getByLabelText('自定义 5 段 Cron 表达式');
    await user.clear(customInput);
    await user.type(customInput, 'invalid-cron');
    await user.click(screen.getByRole('button', { name: '保存' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('5 段格式');

    await user.clear(customInput);
    await user.type(customInput, '30 9 * * *');
    await user.click(screen.getByRole('button', { name: '保存' }));

    await waitFor(() => {
      expect(screen.getByTestId('schedule-row-sched-1')).toHaveTextContent('每日官网巡检');
    });

    // Delete
    await user.click(within(screen.getByTestId('schedule-row-sched-1')).getByRole('button', { name: '删除' }));
    await user.click(screen.getByRole('button', { name: '确认删除' }));
    await waitFor(() => {
      expect(screen.queryByTestId('schedule-row-sched-1')).not.toBeInTheDocument();
    });
  });

  it('creates a CSV_ANALYSIS schedule with inline CSV upload, filters admin CSV sources to owner_id, and supports run-now', async () => {
    const user = userEvent.setup();
    const adminUser: UserRecord = {
      id: 'u-admin',
      username: 'admin',
      is_admin: true,
      created_at: '2026-01-01T00:00:00Z',
      last_login_at: null,
    };
    let schedules: ScheduleRecord[] = [];
    let triggeredRuns: TaskRecord[] = [];
    let createdPayload: Record<string, unknown> | null = null;

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || 'GET';
      if (url === '/auth/me') {
        return new Response(JSON.stringify(adminUser), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/schedules' && method === 'GET') {
        return new Response(JSON.stringify(schedules), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.startsWith('/tasks?task_type=CSV_ANALYSIS')) {
        return new Response(
          JSON.stringify({
            items: [
              makeTask({
                id: 'csv-own-1',
                task_type: 'CSV_ANALYSIS',
                owner_id: 'u-admin',
                params: { source_filename: 'mine.csv' },
              }),
              makeTask({
                id: 'csv-other-2',
                task_type: 'CSV_ANALYSIS',
                owner_id: 'u-other',
                params: { source_filename: 'other_user.csv' },
              }),
            ],
            total: 2,
            page: 1,
            page_size: 100,
            pages: 1,
            counts: {},
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
      }
      if (url === '/tasks/csv' && method === 'POST') {
        return new Response(
          JSON.stringify(
            makeTask({
              id: 'csv-task-99',
              task_type: 'CSV_ANALYSIS',
              owner_id: 'u-admin',
              params: { source_filename: 'sales.csv' },
            }),
          ),
          { status: 201, headers: { 'content-type': 'application/json' } },
        );
      }
      if (url === '/schedules' && method === 'POST') {
        createdPayload = JSON.parse(String(init?.body)) as Record<string, unknown>;
        const rec = makeSchedule({
          id: 'sched-csv',
          name: String(createdPayload.name),
          task_type: 'CSV_ANALYSIS',
          params: createdPayload.params as Record<string, unknown>,
          cron: String(createdPayload.cron),
        });
        schedules = [rec];
        return new Response(JSON.stringify(rec), {
          status: 201,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url.startsWith('/schedules/sched-csv/runs')) {
        return new Response(JSON.stringify(triggeredRuns), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/schedules/sched-csv/run' && method === 'POST') {
        const runTask = makeTask({ id: 'run-task-777' });
        triggeredRuns = [runTask];
        return new Response(JSON.stringify(runTask), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/workspaces/from-task' && method === 'POST') {
        return new Response(JSON.stringify({ workspace_id: 'ws-sched-777', created: true }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    renderSchedules(true);

    await screen.findByText(/暂无定时任务/);
    await user.click(screen.getByRole('button', { name: '新建定时任务' }));
    await user.type(screen.getByLabelText('任务名称'), '每周销售分析');
    await user.selectOptions(screen.getByLabelText('任务类型'), 'CSV_ANALYSIS');

    // Admin filter: shows mine.csv, hides other_user.csv
    const csvSelect = (await screen.findByLabelText('CSV 来源任务（输入快照）')) as HTMLSelectElement;
    await waitFor(() => {
      expect(csvSelect.textContent).toContain('mine.csv');
      expect(csvSelect.textContent).not.toContain('other_user.csv');
    });

    const fileInput = screen.getByLabelText('上传 CSV 快照文件') as HTMLInputElement;
    expect(fileInput.multiple).toBe(true);
    const csvFile = new File(['a,b\n1,2\n'], 'sales.csv', { type: 'text/csv' });
    fireEvent.change(fileInput, { target: { files: [csvFile] } });

    await waitFor(() => {
      expect(csvSelect.value).toBe('csv-task-99');
    });

    await user.click(screen.getByRole('button', { name: '创建' }));

    const row = await screen.findByTestId('schedule-row-sched-csv');
    expect(createdPayload).toMatchObject({
      name: '每周销售分析',
      task_type: 'CSV_ANALYSIS',
      params: { csv_source_task_id: 'csv-task-99' },
    });

    await user.click(within(row).getByRole('button', { name: '立即执行' }));
    expect(await screen.findByText(/已触发「每周销售分析」立即执行/)).toBeInTheDocument();
    const historyList = await screen.findByTestId('schedule-history-list');
    await user.click(within(historyList).getByRole('button'));
    expect(await screen.findByText('Workspace Detail Redirect')).toBeInTheDocument();
  });

  it('sends WEB_COMPARE dimensions array, preserves v2 WEB_ACCEPTANCE checks on edit, and separates execution status from inspection verdict', async () => {
    const user = userEvent.setup();
    let createdComparePayload: Record<string, unknown> | null = null;
    let editedAcceptancePayload: Record<string, unknown> | null = null;

    const v2AcceptanceSchedule = makeSchedule({
      id: 'sched-v2',
      name: '官网健康巡检',
      task_type: 'WEB_ACCEPTANCE',
      params: {
        url: 'https://app.example.com',
        checks: ['navigation', 'console', 'network'],
        check_options: { max_load_ms: 4000 },
      },
      cron: '0 9 * * *',
    });

    const schedules: ScheduleRecord[] = [v2AcceptanceSchedule];

    const v2FailedRun = makeTask({
      id: 'run-v2-fail',
      task_type: 'WEB_ACCEPTANCE',
      status: 'SUCCESS',
      result: { summary: { overall: 'FAIL', passed: false } },
    });
    const v2WarnRun = makeTask({
      id: 'run-v2-warn',
      task_type: 'WEB_ACCEPTANCE',
      status: 'SUCCESS',
      result: { summary: { overall: 'WARN', passed: true } },
    });

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || 'GET';
      if (url === '/schedules' && method === 'GET') {
        return new Response(JSON.stringify(schedules), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/schedules/sched-v2/runs?limit=1') {
        return new Response(JSON.stringify([v2FailedRun]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/schedules/sched-v2/runs?limit=20') {
        return new Response(JSON.stringify([v2FailedRun, v2WarnRun]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/schedules/sched-v2' && method === 'PUT') {
        editedAcceptancePayload = JSON.parse(String(init?.body)) as Record<string, unknown>;
        return new Response(JSON.stringify(v2AcceptanceSchedule), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      if (url === '/schedules' && method === 'POST') {
        createdComparePayload = JSON.parse(String(init?.body)) as Record<string, unknown>;
        return new Response(
          JSON.stringify(
            makeSchedule({
              id: 'sched-cmp',
              name: String(createdComparePayload.name),
              task_type: 'WEB_COMPARE',
              params: createdComparePayload.params as Record<string, unknown>,
            }),
          ),
          { status: 201, headers: { 'content-type': 'application/json' } },
        );
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`);
    });

    renderSchedules();

    // 1. WEB_ACCEPTANCE row separates execution status ("执行完成") from verdict ("未通过", FAIL) and NEVER shows "成功"
    const v2Row = await screen.findByTestId('schedule-row-sched-v2');
    expect(v2Row).toHaveTextContent('执行完成');
    expect(v2Row).toHaveTextContent('未通过');
    expect(v2Row).not.toHaveTextContent('成功');
    expect(v2Row.querySelector('[data-verdict="FAIL"]')).toBeInTheDocument();

    // History modal also shows separated execution status + FAIL/WARN verdicts
    await user.click(within(v2Row).getByRole('button', { name: '历史' }));
    const historyList = await screen.findByTestId('schedule-history-list');
    expect(historyList).toHaveTextContent('执行完成');
    expect(historyList).toHaveTextContent('未通过');
    expect(historyList).toHaveTextContent('需关注');
    expect(historyList.querySelector('[data-verdict="WARN"]')).toBeInTheDocument();
    await user.click(screen.getAllByRole('button', { name: '关闭' })[0]);

    // 2. Edit v2 WEB_ACCEPTANCE schedule without expected_title -> preserves checks & check_options
    await user.click(within(v2Row).getByRole('button', { name: '编辑' }));
    expect(screen.getByTestId('v2-acceptance-preserved-note')).toHaveTextContent('navigation、console、network');
    await user.click(screen.getByRole('button', { name: '保存' }));

    await waitFor(() => {
      expect(editedAcceptancePayload).toMatchObject({
        task_type: 'WEB_ACCEPTANCE',
        params: {
          url: 'https://app.example.com',
          checks: ['navigation', 'console', 'network'],
          check_options: { max_load_ms: 4000 },
        },
      });
    });

    // 3. Create WEB_COMPARE schedule with comma/dunhao-separated dimensions -> params.dimensions: string[]
    await user.click(screen.getByRole('button', { name: '新建定时任务' }));
    await user.type(screen.getByLabelText('任务名称'), '竞品每日对比');
    await user.selectOptions(screen.getByLabelText('任务类型'), 'WEB_COMPARE');
    await user.type(
      screen.getByLabelText(/对比网页列表/),
      'https://a.example.com\nhttps://b.example.com',
    );
    await user.type(screen.getByLabelText(/对比维度/), '价格方案、核心功能, 部署方式');
    await user.click(screen.getByRole('button', { name: '创建' }));

    await waitFor(() => {
      expect(createdComparePayload).toMatchObject({
        name: '竞品每日对比',
        task_type: 'WEB_COMPARE',
        params: {
          urls: ['https://a.example.com', 'https://b.example.com'],
          dimensions: ['价格方案', '核心功能', '部署方式'],
        },
      });
      expect((createdComparePayload?.params as Record<string, unknown>)?.focus).toBeUndefined();
    });
  });
});
