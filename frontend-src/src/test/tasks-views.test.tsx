import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as echarts from 'echarts';
import { tasksApi } from '../api';
import { CsvEchartsView } from '../features/tasks/CsvEchartsView';
import { TaskChatPanel } from '../features/tasks/TaskChatPanel';
import { WebInspectionView } from '../features/tasks/WebInspectionView';
import type { TaskRecord } from '../types';

const mockSetOption = vi.fn();
const mockResize = vi.fn();
const mockDispose = vi.fn();

vi.mock('echarts', () => ({
  init: vi.fn((host: HTMLElement) => {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('width', '760');
    svg.setAttribute('height', '360');
    host.appendChild(svg);
    return {
      setOption: mockSetOption,
      resize: mockResize,
      dispose: mockDispose,
    };
  }),
}));

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return {
    ...actual,
    tasksApi: {
      ...actual.tasksApi,
      getChat: vi.fn(),
      sendChat: vi.fn(),
    },
  };
});

function baseTask(overrides: Partial<TaskRecord>): TaskRecord {
  return {
    id: 'task-view-1',
    task_type: 'CSV_ANALYSIS',
    status: 'SUCCESS',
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
    started_at: '2026-04-01T10:00:01Z',
    finished_at: '2026-04-01T10:00:05Z',
    steps: [],
    artifacts: [],
    ...overrides,
  };
}

describe('Specialized Task Views (CSV ECharts, Web Inspection, Task AI Chat)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(tasksApi.getChat).mockResolvedValue({
      messages: [],
      reply: null,
      available: true,
      degraded_reason: null,
    });
  });

  it('renders CsvEchartsView with multi-dataset switcher, ECharts init/setOption, and zoom lightbox', async () => {
    const csvTask = baseTask({
      id: 'csv-multi-1',
      task_type: 'CSV_ANALYSIS',
      result: {
        summary: {
          kind: 'csv_analysis',
          table_kind: 'multi_dataset',
          rows: 300,
          completeness: 0.96,
          duplicate_rows: 2,
          message: '多数据集分析完成',
          datasets: [
            {
              name: 'sales_q1.csv',
              rows: 150,
              columns: 4,
              completeness: 0.98,
              recommended_view: 'line',
              column_roles: { date: '时间', revenue: '数值' },
              view_options: [
                { id: 'line', label: '趋势折线', enabled: true },
                { id: 'bar', label: '分类柱状', enabled: true },
              ],
              charts: {
                line: { series: [{ name: 'revenue', points: [['01', 100], ['02', 140]] }] },
                bar: { items: [{ label: 'A', value: 120 }, { label: 'B', value: 80 }] },
              },
            },
            {
              name: 'sales_q2.csv',
              rows: 150,
              columns: 4,
              completeness: 0.94,
              recommended_view: 'bar',
              view_options: [{ id: 'bar', label: '分类柱状', enabled: true }],
              charts: {
                bar: { items: [{ label: 'C', value: 200 }] },
              },
            },
          ],
        },
      },
    });

    const { unmount } = render(
      <CsvEchartsView
        task={csvTask}
        onPreviewArtifact={vi.fn()}
        renderSteps={() => <div>steps</div>}
        renderArtifacts={() => <div>artifacts</div>}
      />,
    );

    expect(screen.getByText('多数据集分析完成')).toBeInTheDocument();
    expect(screen.getByText('98%')).toBeInTheDocument();
    expect(screen.getByText('date: 时间')).toBeInTheDocument();
    expect(echarts.init).toHaveBeenCalled();
    expect(mockSetOption).toHaveBeenCalledWith(
      expect.objectContaining({
        series: expect.arrayContaining([expect.objectContaining({ type: 'line' })]),
      }),
      true,
    );

    // Switch chart view to bar
    fireEvent.click(screen.getByRole('tab', { name: '分类柱状' }));
    expect(mockSetOption).toHaveBeenLastCalledWith(
      expect.objectContaining({
        series: expect.arrayContaining([expect.objectContaining({ type: 'bar' })]),
      }),
      true,
    );

    // Switch dataset to sales_q2.csv
    fireEvent.click(screen.getByRole('tab', { name: 'sales_q2.csv' }));
    expect(screen.getByText('94%')).toBeInTheDocument();

    // Open zoom lightbox
    fireEvent.click(screen.getByRole('button', { name: '放大预览' }));
    expect(screen.getByRole('dialog', { name: '图表放大预览' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '关闭预览' }));
    expect(screen.queryByRole('dialog', { name: '图表放大预览' })).not.toBeInTheDocument();

    unmount();
    expect(mockDispose).toHaveBeenCalled();
  });

  it('renders WebInspectionView v2 verdict/tabs and legacy v1 fallback', async () => {
    const v2Task = baseTask({
      id: 'insp-v2',
      task_type: 'WEB_ACCEPTANCE',
      result: {
        summary: {
          report_version: 2,
          overall: 'WARN',
          selected_checks: ['navigation', 'responsive'],
          counts: { PASS: 1, FAIL: 0, WARN: 1, ERROR: 0, NA: 0 },
          coverage: '已检查 2/7 类目标',
          issues: [
            {
              id: 'I-001',
              check: 'responsive',
              level: 'WARN',
              message: '移动端存在横向滚动',
              evidence: 'responsive.json',
            },
          ],
          checks: [
            { id: 'navigation', label: '页面状态与最终地址', status: 'PASS', reason: 'HTTP 200', data: { status: 200 } },
            { id: 'responsive', label: '桌面与手机展示', status: 'WARN', reason: '手机宽度溢出 18px', data: { overflow: 18 } },
          ],
          environment: { browser: 'chromium' },
        },
      },
      artifacts: [
        {
          id: 'art-shot-1',
          task_id: 'insp-v2',
          filename: 'mobile.png',
          relative_path: 'mobile.png',
          content_type: 'image/png',
          size_bytes: 2048,
          created_at: '2026-04-01T10:00:05Z',
        },
      ],
    });

    const { rerender } = render(
      <WebInspectionView
        task={v2Task}
        onPreviewArtifact={vi.fn()}
        onRerunWithConfig={vi.fn()}
        renderSteps={() => <div>steps</div>}
        renderArtifactList={(list) => <div>{list.map((a) => a.filename).join(',')}</div>}
      />,
    );

    expect(screen.getByText('WARN · 需关注')).toBeInTheDocument();
    expect(screen.getByText(/\[I-001\] 移动端存在横向滚动/)).toBeInTheDocument();

    // Jump to checks tab via "查看检查证据"
    fireEvent.click(screen.getByRole('button', { name: '查看检查证据' }));
    expect(screen.getByText('手机宽度溢出 18px')).toBeInTheDocument();

    // Switch to screenshots tab
    fireEvent.click(screen.getByRole('tab', { name: /截图/ }));
    expect(screen.getByAltText('mobile.png')).toBeInTheDocument();

    // Backward compatibility: legacy report_version !== 2
    const legacyTask = baseTask({
      id: 'insp-v1',
      task_type: 'WEB_ACCEPTANCE',
      result: {
        summary: {
          kind: 'web_acceptance',
          passed: true,
          expected_title: 'Old Title',
          actual_title: 'Old Title',
          http_status: 200,
        },
      },
    });
    rerender(
      <WebInspectionView
        task={legacyTask}
        onPreviewArtifact={vi.fn()}
        onRerunWithConfig={vi.fn()}
        renderSteps={() => <div>steps</div>}
        renderArtifactList={() => null}
      />,
    );
    expect(screen.getByText('旧版标题检查')).toBeInTheDocument();
    expect(screen.getByText('PASS · 通过')).toBeInTheDocument();
    await waitFor(() => {
      expect(tasksApi.getChat).toHaveBeenCalledWith('insp-v1');
    });
  });

  it('handles TaskChatPanel history, follow-up send, and degraded LLM state', async () => {
    const task = baseTask({ id: 'chat-task-1', task_type: 'WEB_DIGEST' });
    vi.mocked(tasksApi.getChat).mockResolvedValue({
      messages: [
        {
          id: 'm1',
          task_id: 'chat-task-1',
          role: 'assistant',
          content: '已整理完成，包含 **核心结论**。',
          created_at: '2026-04-01T10:00:05Z',
        },
      ],
      reply: null,
      available: true,
      degraded_reason: null,
    });
    vi.mocked(tasksApi.sendChat).mockResolvedValue({
      messages: [
        {
          id: 'm1',
          task_id: 'chat-task-1',
          role: 'assistant',
          content: '已整理完成，包含 **核心结论**。',
          created_at: '2026-04-01T10:00:05Z',
        },
        {
          id: 'm2',
          task_id: 'chat-task-1',
          role: 'user',
          content: '重点是什么？',
          created_at: '2026-04-01T10:00:10Z',
        },
        {
          id: 'm3',
          task_id: 'chat-task-1',
          role: 'assistant',
          content: '重点在于性能优化。',
          created_at: '2026-04-01T10:00:11Z',
        },
      ],
      reply: null,
      available: true,
      degraded_reason: null,
    });

    const { rerender } = render(<TaskChatPanel task={task} />);

    expect(await screen.findByText('核心结论')).toBeInTheDocument();

    const input = screen.getByLabelText('提问输入框');
    fireEvent.change(input, { target: { value: '重点是什么？' } });
    fireEvent.click(screen.getByRole('button', { name: '发送' }));

    await waitFor(() => {
      expect(tasksApi.sendChat).toHaveBeenCalledWith('chat-task-1', '重点是什么？');
    });
    expect(await screen.findByText('重点在于性能优化。')).toBeInTheDocument();

    // Now test degraded / unconfigured LLM state on a different task
    const degradedTask = baseTask({ id: 'chat-task-degraded', task_type: 'WEB_DIGEST' });
    vi.mocked(tasksApi.getChat).mockResolvedValue({
      messages: [],
      reply: null,
      available: false,
      degraded_reason: '未配置 LLM API Key',
    });

    rerender(<TaskChatPanel task={degradedTask} />);
    expect(await screen.findByTestId('chat-degraded-notice')).toHaveTextContent('未配置 LLM API Key');
    expect(screen.getByLabelText('提问输入框')).toBeDisabled();
  });
});
