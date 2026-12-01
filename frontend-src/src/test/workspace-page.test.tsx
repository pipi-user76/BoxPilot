import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { WorkspacePage } from '../pages/WorkspacePage';
import { workspaceApi } from '../api';

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return {
    ...actual,
    workspaceApi: {
      list: vi.fn(),
      create: vi.fn(),
      listResources: vi.fn(),
      uploadResource: vi.fn(),
      importFromTask: vi.fn(),
      deleteResource: vi.fn(),
      previewResourceFile: vi.fn(),
      getMemory: vi.fn(),
      updateMemory: vi.fn(),
      listWiki: vi.fn(),
      saveWiki: vi.fn(),
      deleteWiki: vi.fn(),
      generateWiki: vi.fn(),
      getRunCheckpoint: vi.fn(),
      listSkills: vi.fn(),
      listRuns: vi.fn(),
      cancelRun: vi.fn(),
      listArtifacts: vi.fn(),
      artifactDownloadUrl: vi.fn(() => '/download'),
      artifactContent: vi.fn(),
      streamRun: vi.fn(),
    },
  };
});

describe('WorkspacePage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(workspaceApi.list).mockResolvedValue([
      {
        id: 'ws_demo',
        owner_id: 'local',
        name: '默认云端工作空间',
        description: '',
        resource_count: 1,
        created_at: '2026-12-01T00:00:00Z',
        updated_at: '2026-12-01T00:00:00Z',
      },
    ]);
    vi.mocked(workspaceApi.listResources).mockResolvedValue([
      {
        id: 'res_1',
        workspace_id: 'ws_demo',
        owner_id: 'local',
        kind: 'csv',
        title: 'sales.csv',
        current_revision: 'rev_001',
        brief: 'CSV(99行x11列)',
        files: [
          {
            path: 'sales.csv',
            sha256: 'abc',
            size_bytes: 1200,
            mime: 'text/csv',
            role: 'original',
            truncated: false,
            hint: '',
            headings: [],
            columns: ['date', 'amount'],
            top_keys: [],
          },
        ],
        created_at: '2026-12-01T00:00:00Z',
        updated_at: '2026-12-01T00:00:00Z',
      },
    ]);
    vi.mocked(workspaceApi.listSkills).mockResolvedValue([
      {
        name: 'csv-data-analyst',
        version: 'v1',
        description: '全量 CSV 分析与可视化',
        triggers: ['CSV'],
        compatibility: 'BoxPilot',
        recommended_max_steps: 6,
        status: 'enabled',
        content_hash: 'hash1',
        license: 'Apache-2.0',
      },
    ]);
    vi.mocked(workspaceApi.getMemory).mockResolvedValue({
      workspace_id: 'ws_demo',
      content: '# 记忆\n- 偏好中文表格',
      char_count: 12,
      max_chars: 6000,
    });
    vi.mocked(workspaceApi.updateMemory).mockResolvedValue({
      workspace_id: 'ws_demo',
      content: '# 记忆\n- 已更新偏好',
      char_count: 12,
      max_chars: 6000,
    });
    vi.mocked(workspaceApi.listArtifacts).mockResolvedValue([]);
    vi.mocked(workspaceApi.listRuns).mockResolvedValue([]);
    vi.mocked(workspaceApi.listWiki).mockResolvedValue([
      {
        workspace_id: 'ws_demo',
        slug: 'overview',
        title: '专题概览',
        content: '# 专题概览\n- 含 sales.csv 核心发现',
        char_count: 24,
      },
    ]);
    vi.mocked(workspaceApi.generateWiki).mockResolvedValue({
      workspace_id: 'ws_demo',
      slug: 'overview',
      title: '专题概览',
      content: '# 专题概览\n- 已重新汇总',
      char_count: 18,
    });
    vi.mocked(workspaceApi.saveWiki).mockResolvedValue({
      workspace_id: 'ws_demo',
      slug: 'overview',
      title: '专题概览',
      content: '# 专题概览\n- 已保存',
      char_count: 16,
    });
  });

  it('renders resources, L2 wiki, memory editor and skills tabs', async () => {
    render(
      <MemoryRouter initialEntries={['/agent.html']}>
        <WorkspacePage />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getAllByText('sales.csv').length).toBeGreaterThan(0);
    });

    fireEvent.click(screen.getByText(/专题 Wiki/));
    await waitFor(() => {
      expect(screen.getByDisplayValue(/含 sales\.csv 核心发现/)).toBeInTheDocument();
    });
    fireEvent.click(screen.getByText('生成/更新 Wiki'));
    await waitFor(() => {
      expect(workspaceApi.generateWiki).toHaveBeenCalled();
    });

    fireEvent.click(screen.getByText('记忆'));
    await waitFor(() => {
      expect(screen.getByDisplayValue(/偏好中文表格/)).toBeInTheDocument();
    });
    fireEvent.click(screen.getByText('保存记忆'));
    await waitFor(() => {
      expect(workspaceApi.updateMemory).toHaveBeenCalledWith('ws_demo', '# 记忆\n- 偏好中文表格');
    });

    fireEvent.click(screen.getByText(/Skills/));
    await waitFor(() => {
      expect(screen.getByText('csv-data-analyst')).toBeInTheDocument();
    });
  });
});
