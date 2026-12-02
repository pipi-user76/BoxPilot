import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ConversationHistory } from '../components/ConversationHistory';
import { WorkspacePage } from '../pages/WorkspacePage';
import { workspaceApi } from '../api';
import { pendingKey } from '../features/workspace/StartConversation';

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return { ...actual, workspaceApi: { ...actual.workspaceApi, list: vi.fn(), listResources: vi.fn(), listRuns: vi.fn(), listArtifacts: vi.fn(), streamRun: vi.fn(), cancelRun: vi.fn() } };
});
const run = (id: string, question: string) => ({ id, question, created_at: '2026-12-02', status: 'succeeded', answer: '回答：' + question, artifacts: [], evidences: [], steps_used: 1 });

describe('conversation workspace', () => {
  beforeEach(() => {
    vi.clearAllMocks(); sessionStorage.clear();
    vi.mocked(workspaceApi.list).mockResolvedValue([{ id: 'ws_a', name: '数据分析会话' }, { id: 'ws_b', name: '研究会话' }] as never);
    vi.mocked(workspaceApi.listResources).mockResolvedValue([]);
    vi.mocked(workspaceApi.listArtifacts).mockResolvedValue([]);
    vi.mocked(workspaceApi.listRuns).mockImplementation(async id => [run('r_' + id, id === 'ws_a' ? '分析甲文件' : '研究乙主题')] as never);
  });
  it('switches independent sessions without mixing their messages', async () => {
    render(<MemoryRouter initialEntries={['/agent?workspace=ws_a']}><ConversationHistory /><WorkspacePage /></MemoryRouter>);
    expect(await screen.findByText('分析甲文件')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('link', { name: '研究会话' }));
    expect(await screen.findByText('研究乙主题')).toBeInTheDocument();
    expect(screen.queryByText('分析甲文件')).not.toBeInTheDocument();
    expect(workspaceApi.listRuns).toHaveBeenCalledWith('ws_b', 'default');
  });
  it('automatically executes the initial submitted prompt once with an idempotency key', async () => {
    vi.mocked(workspaceApi.listRuns).mockResolvedValue([]);
    sessionStorage.setItem(pendingKey('ws_a'), JSON.stringify({ prompt: '开始分析', requestId: 'request-1' }));
    vi.mocked(workspaceApi.streamRun).mockImplementation(async (_id, _payload, onEvent) => { onEvent({ event: 'run_started', data: { run_id: 'run1' } }); });
    render(<MemoryRouter initialEntries={['/agent?workspace=ws_a']}><ConversationHistory /><WorkspacePage /></MemoryRouter>);
    await waitFor(() => expect(workspaceApi.streamRun).toHaveBeenCalledTimes(1));
    expect(workspaceApi.streamRun).toHaveBeenCalledWith('ws_a', expect.objectContaining({ question: '开始分析', request_id: 'request-1' }), expect.any(Function), expect.any(AbortSignal));
    expect(sessionStorage.getItem(pendingKey('ws_a'))).toBeNull();
  });
});
