import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { kbApi, tasksApi } from '../api';
import { ArtifactPreviewModal } from '../features/tasks/ArtifactPreviewModal';
import { KbIngestModal } from '../features/tasks/KbIngestModal';
import type { Artifact } from '../types';

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return {
    ...actual,
    tasksApi: {
      ...actual.tasksApi,
      previewArtifact: vi.fn(),
    },
    kbApi: {
      ...actual.kbApi,
      list: vi.fn(),
      create: vi.fn(),
      ingestTask: vi.fn(),
    },
  };
});

function makeArtifact(overrides: Partial<Artifact> = {}): Artifact {
  return {
    id: 'art-1',
    task_id: 'task-1',
    filename: 'report.md',
    relative_path: 'report.md',
    content_type: 'text/markdown',
    size_bytes: 2048,
    created_at: '2026-04-01T10:00:00Z',
    ...overrides,
  };
}

describe('ArtifactPreviewModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders text preview with truncation indicator and closes on Escape', async () => {
    const onClose = vi.fn();
    vi.mocked(tasksApi.previewArtifact).mockResolvedValue({
      id: 'art-1',
      filename: 'report.md',
      content_type: 'text/markdown',
      size_bytes: 4096,
      kind: 'text',
      text: '# Report Heading\nSummary line',
      truncated: true,
      url: '/artifacts/art-1/download',
    });

    render(<ArtifactPreviewModal artifact={makeArtifact()} onClose={onClose} />);

    expect(await screen.findByRole('heading', { name: 'Report Heading' })).toBeInTheDocument();
    expect(screen.getByText(/内容已截断/)).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('renders image, binary fallback, and error states', async () => {
    const onClose = vi.fn();
    vi.mocked(tasksApi.previewArtifact).mockResolvedValueOnce({
      id: 'art-img',
      filename: 'desktop.png',
      content_type: 'image/png',
      size_bytes: 12000,
      kind: 'image',
      text: null,
      truncated: false,
      url: '/artifacts/art-img/download?inline=1',
    });

    const { rerender } = render(
      <ArtifactPreviewModal
        artifact={makeArtifact({ id: 'art-img', filename: 'desktop.png', content_type: 'image/png' })}
        onClose={onClose}
      />,
    );
    const img = await screen.findByAltText('desktop.png');
    expect(img).toHaveAttribute('src', '/artifacts/art-img/download?inline=1');

    // Binary fallback
    vi.mocked(tasksApi.previewArtifact).mockResolvedValueOnce({
      id: 'art-bin',
      filename: 'bundle.zip',
      content_type: 'application/zip',
      size_bytes: 50000,
      kind: 'binary',
      text: null,
      truncated: false,
      url: '/artifacts/art-bin/download',
    });
    rerender(
      <ArtifactPreviewModal
        artifact={makeArtifact({ id: 'art-bin', filename: 'bundle.zip', content_type: 'application/zip' })}
        onClose={onClose}
      />,
    );
    expect(await screen.findByText(/不支持在线预览/)).toBeInTheDocument();

    // Error state
    vi.mocked(tasksApi.previewArtifact).mockRejectedValueOnce(new Error('文件不存在'));
    rerender(
      <ArtifactPreviewModal
        artifact={makeArtifact({ id: 'art-err', filename: 'missing.txt' })}
        onClose={onClose}
      />,
    );
    expect(await screen.findByText('文件不存在')).toBeInTheDocument();
  });
});

describe('KbIngestModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('ingests a task into an existing knowledge base and closes on success', async () => {
    const onClose = vi.fn();
    const onIngested = vi.fn();
    vi.mocked(kbApi.list).mockResolvedValue([
      { id: 'kb-1', name: '技术资料', note: '', owner_id: 'u1', created_at: '2026-04-01T00:00:00Z' },
    ]);
    vi.mocked(kbApi.ingestTask).mockResolvedValue([]);

    render(<KbIngestModal open taskId="task-9" onClose={onClose} onIngested={onIngested} />);

    expect(await screen.findByRole('option', { name: '技术资料' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '确认入库' }));

    await waitFor(() => {
      expect(kbApi.ingestTask).toHaveBeenCalledWith('kb-1', {
        task_id: 'task-9',
        include_chat: true,
      });
    });
    expect(onIngested).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('supports creating a __new__ knowledge base, validates empty name, and closes on Escape', async () => {
    const onClose = vi.fn();
    const onIngested = vi.fn();
    vi.mocked(kbApi.list).mockResolvedValue([]);
    vi.mocked(kbApi.create).mockResolvedValue({
      id: 'kb-new',
      name: '架构选型',
      note: '',
      owner_id: 'u1',
      created_at: '2026-04-01T00:00:00Z',
    });
    vi.mocked(kbApi.ingestTask).mockResolvedValue([]);

    render(<KbIngestModal open taskId="task-10" onClose={onClose} onIngested={onIngested} />);

    const nameInput = await screen.findByPlaceholderText('例如：框架选型资料');

    // Empty name -> validation error
    fireEvent.click(screen.getByRole('button', { name: '确认入库' }));
    expect(await screen.findByText('请给新知识库起个名字')).toBeInTheDocument();

    // Uncheck include_chat, fill name, submit
    fireEvent.click(screen.getByLabelText('同时存入这段对话（问题和回答）'));
    fireEvent.change(nameInput, { target: { value: '架构选型' } });
    fireEvent.click(screen.getByRole('button', { name: '确认入库' }));

    await waitFor(() => {
      expect(kbApi.create).toHaveBeenCalledWith({ name: '架构选型', note: '' });
      expect(kbApi.ingestTask).toHaveBeenCalledWith('kb-new', {
        task_id: 'task-10',
        include_chat: false,
      });
    });
    expect(onIngested).toHaveBeenCalledTimes(1);

    // Escape closes modal
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalled();
  });
});
