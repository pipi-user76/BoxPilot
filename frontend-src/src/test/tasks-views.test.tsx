import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as echarts from 'echarts';
import { tasksApi } from '../api';
import { buildCsvEchartsOption, CsvEchartsView } from '../features/tasks/CsvEchartsView';
import { TaskChatPanel } from '../features/tasks/TaskChatPanel';
import { normalizeIssueVerdict, WebInspectionView } from '../features/tasks/WebInspectionView';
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

  it('builds ECharts options for pie, heatmap, scatter, and mindmap chart types', () => {
    const colors = ['#466F87', '#78B6C8', '#F2D98E', '#E48578', '#98AF1E'];

    const pieOpt = buildCsvEchartsOption(
      'pie',
      { items: [{ label: 'East', value: 60 }, { label: 'West', value: 40 }] },
      colors,
    );
    expect(pieOpt?.series).toEqual(
      expect.arrayContaining([expect.objectContaining({ type: 'pie' })]),
    );

    const heatmapOpt = buildCsvEchartsOption(
      'heatmap',
      {
        x_labels: ['Jan', 'Feb'],
        y_labels: ['A', 'B'],
        cells: [
          { x: 'Jan', y: 'A', value: 10 },
          { x: 'Feb', y: 'B', value: 25 },
        ],
      },
      colors,
    );
    expect(heatmapOpt?.series).toEqual(
      expect.arrayContaining([expect.objectContaining({ type: 'heatmap' })]),
    );
    expect(heatmapOpt?.visualMap).toBeDefined();

    const scatterOpt = buildCsvEchartsOption(
      'scatter',
      { x_label: 'Age', y_label: 'Score', points: [[20, 88], [30, 95]] },
      colors,
    );
    expect(scatterOpt?.series).toEqual(
      expect.arrayContaining([expect.objectContaining({ type: 'scatter' })]),
    );

    const mindmapOpt = buildCsvEchartsOption(
      'mindmap',
      { root: { name: 'Root', children: [{ name: 'Col1', value: '100%' }] } },
      colors,
    );
    expect(mindmapOpt?.series).toEqual(
      expect.arrayContaining([expect.objectContaining({ type: 'tree' })]),
    );
  });

  it('renders CsvEchartsView with 0-100 completeness (including 1%), multi-dataset switcher, lightbox Escape, and SVG/PNG export', async () => {
    const createObjectURL = vi.fn(() => 'blob:mock-chart');
    const revokeObjectURL = vi.fn();
    const anchorClickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true });
    Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, configurable: true });

    const csvTask = baseTask({
      id: 'csv-multi-1',
      task_type: 'CSV_ANALYSIS',
      result: {
        summary: {
          kind: 'csv_analysis',
          table_kind: 'multi_dataset',
          rows: 300,
          completeness: 96,
          duplicate_rows: 2,
          message: '多数据集分析完成',
          datasets: [
            {
              name: 'sales_q1.csv',
              rows: 150,
              columns: 4,
              completeness: 98,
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
              name: 'sparse_q2.csv',
              rows: 150,
              columns: 4,
              completeness: 1.0,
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

    // Switch chart view to bar
    fireEvent.click(screen.getByRole('tab', { name: '分类柱状' }));
    expect(mockSetOption).toHaveBeenLastCalledWith(
      expect.objectContaining({
        series: expect.arrayContaining([expect.objectContaining({ type: 'bar' })]),
      }),
      true,
    );

    // Export SVG & PNG
    fireEvent.click(screen.getByRole('button', { name: '下载 SVG' }));
    expect(createObjectURL).toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '下载 PNG' }));
    expect(createObjectURL.mock.calls.length).toBeGreaterThanOrEqual(2);

    // Switch dataset to sparse_q2.csv -> completeness 1.0 must render "1%", NOT "100%"
    fireEvent.click(screen.getByRole('tab', { name: 'sparse_q2.csv' }));
    expect(screen.getByText('1%')).toBeInTheDocument();

    // Open zoom lightbox and close via Escape
    fireEvent.click(screen.getByRole('button', { name: '放大预览' }));
    expect(screen.getByRole('dialog', { name: '图表放大预览' })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: '图表放大预览' })).not.toBeInTheDocument();

    await waitFor(() => {
      expect(tasksApi.getChat).toHaveBeenCalledWith('csv-multi-1');
    });

    unmount();
    expect(mockDispose).toHaveBeenCalled();
    anchorClickSpy.mockRestore();
  });

  it('renders WebInspectionView with backend 严重/提示 levels, expected/actual, AI [I-001] jump, rerun, and v1 fallback', async () => {
    expect(normalizeIssueVerdict('严重')).toBe('FAIL');
    expect(normalizeIssueVerdict('提示')).toBe('WARN');
    expect(normalizeIssueVerdict('ERROR')).toBe('ERROR');

    vi.mocked(tasksApi.getChat).mockResolvedValue({
      messages: [
        {
          id: 'c1',
          task_id: 'insp-v2',
          role: 'assistant',
          content: '请优先处理 [I-001] 图片加载异常。',
          created_at: '2026-04-01T10:00:08Z',
        },
      ],
      reply: null,
      available: true,
      degraded_reason: null,
    });

    const onRerun = vi.fn();
    const v2Task = baseTask({
      id: 'insp-v2',
      task_type: 'WEB_ACCEPTANCE',
      result: {
        summary: {
          report_version: 2,
          overall: 'FAIL',
          selected_checks: ['images', 'responsive'],
          counts: { PASS: 0, FAIL: 1, WARN: 1, ERROR: 0, NA: 0 },
          coverage: '已检查 2/7 类目标',
          issues: [
            {
              id: 'I-001',
              check: 'images',
              level: '严重',
              message: '首屏有 2 张图片加载失败',
              expected: '全部可见图片加载成功',
              actual: '2 张图片 naturalWidth=0',
              evidence: 'images.json',
            },
            {
              id: 'I-002',
              check: 'responsive',
              level: '提示',
              message: '移动端存在轻微横向滚动',
              expected: '无横向溢出',
              actual: '溢出 18px',
              evidence: 'responsive.json',
            },
          ],
          checks: [
            { id: 'images', label: '图片加载', status: 'FAIL', reason: '2 张破损', data: { broken: 2 } },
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
        onRerunWithConfig={onRerun}
        renderSteps={() => <div>steps</div>}
        renderArtifactList={(list) => <div>{list.map((a) => a.filename).join(',')}</div>}
      />,
    );

    // Check mapped verdict styling on backend Chinese issue levels & expected/actual rendering
    const severeBadge = screen.getByText('严重');
    expect(severeBadge).toHaveAttribute('data-verdict', 'FAIL');
    const warnBadge = screen.getByText('提示');
    expect(warnBadge).toHaveAttribute('data-verdict', 'WARN');
    expect(screen.getByText('全部可见图片加载成功')).toBeInTheDocument();
    expect(screen.getByText('2 张图片 naturalWidth=0')).toBeInTheDocument();

    // Click "按原配置重跑"
    fireEvent.click(screen.getByRole('button', { name: '按原配置重跑' }));
    expect(onRerun).toHaveBeenCalledWith(v2Task);

    // Click AI citation button "[I-001] 查看证据" -> switches to Checks tab
    const citationBtn = await screen.findByRole('button', { name: '[I-001] 查看证据' });
    fireEvent.click(citationBtn);
    expect(screen.getByText('2 张破损')).toBeInTheDocument();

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
