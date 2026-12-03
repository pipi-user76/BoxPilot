import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { artifactDisplayTitle, ArtifactViewer } from '../features/workspace/ArtifactViewer';
import type { AgentArtifactRecord } from '../types';

vi.mock('echarts', () => ({
  init: vi.fn(() => ({
    setOption: vi.fn(),
    resize: vi.fn(),
    dispose: vi.fn(),
  })),
}));

const makeArtifact = (overrides: Partial<AgentArtifactRecord>): AgentArtifactRecord => ({
  id: 'art_1',
  workspace_id: 'ws_1',
  run_id: 'run_1',
  owner_id: 'local',
  filename: 'summary.json',
  relative_path: 'exports/run_1/summary.json',
  mime: 'application/json',
  size_bytes: 2048,
  sha256: 'abc123',
  kind: 'file',
  created_at: '2026-12-02T10:00:00Z',
  ...overrides,
});

describe('ArtifactViewer rich views', () => {
  it('renders interactive multi-chart dashboard for CSV summary.json', () => {
    const summaryJson = JSON.stringify({
      version: 3,
      dataset_count: 1,
      rows: 99,
      columns: 11,
      completeness: 99.1,
      duplicate_rows: 3,
      table_kind: 'mixed',
      recommended_view: 'bar',
      datasets: [
        {
          name: 'normal.csv',
          rows: 99,
          columns: 11,
          completeness: 99.1,
          duplicate_rows: 3,
          table_kind: 'mixed',
          recommended_view: 'bar',
          view_options: [
            { id: 'bar', label: '柱状图', enabled: true },
            { id: 'line', label: '折线图', enabled: true },
            { id: 'pie', label: '饼图', enabled: false, reason: '类别过多' },
          ],
          charts: {
            bar: {
              title: '门店与实付金额',
              items: [
                { label: '上海店', value: 520 },
                { label: '北京店', value: 480 },
              ],
            },
            line: {
              title: '日期趋势',
              series: [{ name: '实付金额', points: [['2026-01-01', 100], ['2026-01-02', 200]] }],
            },
          },
          profile: { columns: [{ name: '门店', role: 'category' }] },
        },
      ],
    });

    render(
      <ArtifactViewer
        workspaceId="ws_1"
        artifact={makeArtifact({ filename: 'summary.json' })}
        content={summaryJson}
        onClose={() => {}}
      />,
    );

    expect(screen.getByTestId('workspace-csv-dashboard')).toBeInTheDocument();
    expect(screen.getByText('99 行 × 11 列')).toBeInTheDocument();
    expect(screen.getByText('99%')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /柱状图/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /折线图/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /饼图/ })).toBeDisabled();

    fireEvent.click(screen.getByRole('tab', { name: /折线图/ }));
    expect(screen.getByText('日期趋势')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '原始 JSON' }));
    expect(screen.getByRole('button', { name: '返回图表' })).toBeInTheDocument();
  });

  it('renders structured verdict summary for WEB_ACCEPTANCE acceptance.json', () => {
    const acceptanceJson = JSON.stringify({
      report_version: 2,
      overall: 'FAIL',
      counts: { PASS: 2, FAIL: 1, WARN: 0, ERROR: 0, NA: 0 },
      issues: [{ id: 'IMG-1', level: 'FAIL', message: '存在失效图片' }],
      checks: [
        { id: 'navigation', label: '页面访问', status: 'PASS', reason: 'HTTP 200' },
        { id: 'images', label: '图片加载', status: 'FAIL', reason: '1 张失效' },
      ],
    });

    render(
      <ArtifactViewer
        workspaceId="ws_1"
        artifact={makeArtifact({ filename: 'acceptance.json' })}
        content={acceptanceJson}
        onClose={() => {}}
      />,
    );

    expect(screen.getByTestId('workspace-inspection-summary')).toBeInTheDocument();
    expect(screen.getByText(/FAIL · 未通过/)).toBeInTheDocument();
    expect(screen.getByText(/\[IMG-1\] 存在失效图片/)).toBeInTheDocument();
    expect(screen.getByText('图片加载')).toBeInTheDocument();
  });

  it('humanizes English follow-up filenames into Chinese titles and surfaces KB archive button', () => {
    const csvArt = makeArtifact({ filename: 'store_category_sales.csv', kind: 'csv', mime: 'text/csv' });
    expect(artifactDisplayTitle(csvArt)).toBe('门店品类销售汇总表');
    expect(artifactDisplayTitle(makeArtifact({ filename: 'test.log', kind: 'file' }))).toBe('测试运行日志');
    expect(artifactDisplayTitle(makeArtifact({ filename: 'repo-map.json', kind: 'file' }))).toBe('仓库结构索引');
    expect(
      artifactDisplayTitle(makeArtifact({ filename: 'digest--Python_AI智能爬虫实践.md', kind: 'markdown' })),
    ).toBe('网页导读 · Python AI智能爬虫实践');
    expect(
      artifactDisplayTitle(makeArtifact({ filename: 'screenshot--blog.csdn.net.png', kind: 'image' })),
    ).toBe('网页截图 · blog.csdn.net');
    expect(
      artifactDisplayTitle(makeArtifact({ filename: '884bb791-digest.md', kind: 'markdown' })),
    ).toBe('网页导读 · #884bb791');

    render(
      <ArtifactViewer
        workspaceId="ws_1"
        artifact={csvArt}
        content={'门店,销售额\n上海店,1200\n'}
        onClose={() => {}}
      />,
    );
    expect(screen.getByRole('button', { name: '存至知识库' })).toBeInTheDocument();
  });
});
