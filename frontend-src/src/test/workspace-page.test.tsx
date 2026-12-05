import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ConversationHistory } from '../components/ConversationHistory';
import { WorkspacePage } from '../pages/WorkspacePage';
import { workspaceApi } from '../api';
import { pendingKey } from '../features/workspace/StartConversation';

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return {
    ...actual,
    workspaceApi: {
      ...actual.workspaceApi,
      list: vi.fn(),
      update: vi.fn(),
      autoTitle: vi.fn(),
      delete: vi.fn(),
      listFolders: vi.fn(),
      createFolder: vi.fn(),
      renameFolder: vi.fn(),
      deleteFolder: vi.fn(),
      listResources: vi.fn(),
      listRuns: vi.fn(),
      listArtifacts: vi.fn(),
      setArtifactPinned: vi.fn(),
      streamRun: vi.fn(),
      cancelRun: vi.fn(),
      getRunCheckpoint: vi.fn(),
      resumeRun: vi.fn(),
    },
  };
});
const run = (id: string, question: string) => ({ id, question, created_at: '2026-12-02', status: 'succeeded', answer: '回答：' + question, artifacts: [], evidences: [], steps_used: 1 });

describe('conversation workspace', () => {
  beforeEach(() => {
    vi.clearAllMocks(); sessionStorage.clear();
    vi.mocked(workspaceApi.list).mockResolvedValue([{ id: 'ws_a', name: '数据分析会话' }, { id: 'ws_b', name: '研究会话' }] as never);
    vi.mocked(workspaceApi.listFolders).mockResolvedValue([]);
    vi.mocked(workspaceApi.listResources).mockResolvedValue([]);
    vi.mocked(workspaceApi.listArtifacts).mockResolvedValue([]);
    vi.mocked(workspaceApi.listRuns).mockImplementation(async id => [run('r_' + id, id === 'ws_a' ? '分析甲文件' : '研究乙主题')] as never);
    vi.mocked(workspaceApi.getRunCheckpoint).mockResolvedValue({ available: false, run_id: '' } as never);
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

  it('supports retrying or editing a completed turn in the workspace', async () => {
    vi.mocked(workspaceApi.listArtifacts).mockResolvedValue([
      {
        id: 'art_old',
        workspace_id: 'ws_a',
        run_id: 'r_ws_a',
        owner_id: 'u1',
        filename: 'old-report.md',
        relative_path: 'exports/r_ws_a/art_old_old-report.md',
        mime: 'text/markdown',
        size_bytes: 128,
        sha256: 'abc',
        kind: 'markdown',
        created_at: '2026-12-02',
      },
    ]);
    vi.mocked(workspaceApi.streamRun).mockImplementation(async (_id, _payload, onEvent) => {
      onEvent({ event: 'run_started', data: { run_id: 'r_ws_a' } });
    });
    render(<MemoryRouter initialEntries={['/agent?workspace=ws_a']}><WorkspacePage /></MemoryRouter>);
    expect((await screen.findAllByText('分析甲文件')).length).toBeGreaterThan(0);
    expect(screen.getByText(/old-report\.md/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '编辑后重试' }));
    expect(screen.getByLabelText('会话任务或追问')).toHaveValue('分析甲文件');
    fireEvent.click(screen.getByRole('button', { name: /重新生成/ }));
    await waitFor(() =>
      expect(workspaceApi.streamRun).toHaveBeenCalledWith(
        'ws_a',
        expect.objectContaining({ question: '分析甲文件', replace_run_id: 'r_ws_a' }),
        expect.any(Function),
        expect.any(AbortSignal),
      ),
    );
  });

  it('supports three-dot session menu (rename, move to folder, delete with confirmation) and folder creation', async () => {
    vi.mocked(workspaceApi.delete).mockResolvedValue(undefined);
    vi.mocked(workspaceApi.update).mockImplementation(async (id, payload) => ({
      id,
      owner_id: 'u1',
      name: payload.name || (id === 'ws_a' ? '数据分析会话' : '研究会话'),
      description: '',
      folder_id: 'folder_id' in payload ? payload.folder_id : null,
      resource_count: 0,
      created_at: '2026-12-02',
      updated_at: '2026-12-02',
    }));
    vi.mocked(workspaceApi.createFolder).mockResolvedValue({
      id: 'fld_1',
      owner_id: 'u1',
      name: '重点调研',
      created_at: '2026-12-02',
      updated_at: '2026-12-02',
    });

    render(
      <MemoryRouter initialEntries={['/agent?workspace=ws_a']}>
        <ConversationHistory />
        <WorkspacePage />
      </MemoryRouter>,
    );
    expect(await screen.findByRole('link', { name: '研究会话' })).toBeInTheDocument();

    // 1. 新建会话文件夹并勾选已有历史对话，置顶显示且可展开
    fireEvent.click(screen.getByRole('button', { name: '+ 新建会话文件夹' }));
    fireEvent.change(screen.getByLabelText('文件夹名称'), { target: { value: '重点调研' } });
    fireEvent.click(screen.getByLabelText('数据分析会话'));
    fireEvent.click(screen.getByRole('button', { name: '创建文件夹' }));
    await waitFor(() => expect(workspaceApi.createFolder).toHaveBeenCalledWith('重点调研', ['ws_a']));
    expect(await screen.findByRole('button', { name: /^重点调研/ })).toHaveAttribute('aria-expanded', 'true');

    // 2. 通过三点省略菜单重命名会话
    fireEvent.click(screen.getByRole('button', { name: '更多操作 研究会话' }));
    expect(screen.getByRole('menuitem', { name: '重命名' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '加入文件夹' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '删除对话' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('menuitem', { name: '重命名' }));
    fireEvent.change(screen.getByLabelText('新名称'), { target: { value: '深度调研主题' } });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() =>
      expect(workspaceApi.update).toHaveBeenCalledWith('ws_b', { name: '深度调研主题' }),
    );
    expect(await screen.findByRole('link', { name: '深度调研主题' })).toBeInTheDocument();

    // 3. 通过三点省略菜单加入文件夹
    fireEvent.click(screen.getByRole('button', { name: '更多操作 深度调研主题' }));
    fireEvent.click(screen.getByRole('menuitem', { name: '加入文件夹' }));
    fireEvent.click(screen.getByRole('button', { name: '重点调研' }));
    await waitFor(() =>
      expect(workspaceApi.update).toHaveBeenCalledWith('ws_b', { folder_id: 'fld_1' }),
    );

    // 4. 通过三点省略菜单删除对话（含二次确认弹窗）
    fireEvent.click(screen.getByRole('button', { name: '更多操作 深度调研主题' }));
    fireEvent.click(screen.getByRole('menuitem', { name: '删除对话' }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByText(/确定要删除历史会话「深度调研主题」吗/)).toBeInTheDocument();
    expect(workspaceApi.delete).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: '取消' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(workspaceApi.delete).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: '更多操作 深度调研主题' }));
    fireEvent.click(screen.getByRole('menuitem', { name: '删除对话' }));
    fireEvent.click(screen.getByRole('button', { name: '确认删除' }));
    await waitFor(() => expect(workspaceApi.delete).toHaveBeenCalledWith('ws_b'));
    await waitFor(() => expect(screen.queryByRole('link', { name: '深度调研主题' })).not.toBeInTheDocument());
  });

  it('stops a running task cleanly and lets the user continue after stopping', async () => {
    let status: 'running' | 'cancelled' = 'running';
    vi.mocked(workspaceApi.listRuns).mockImplementation(async () => [
      {
        id: 'run_live',
        question: '深度分析仓库',
        created_at: '2026-12-02',
        status,
        answer: status === 'cancelled' ? '已按用户请求停止，可点击「继续执行」恢复任务。' : '',
        artifacts: [],
        evidences: [],
        steps_used: 1,
      },
    ] as never);
    vi.mocked(workspaceApi.cancelRun).mockImplementation(async () => {
      status = 'cancelled';
      return { cancelled: true, run_id: 'run_live' } as never;
    });
    let resolveStream!: () => void;
    vi.mocked(workspaceApi.streamRun).mockImplementation(async (_id, _payload, onEvent) => {
      onEvent({ event: 'run_started', data: { run_id: 'run_resumed' } });
      await new Promise<void>((r) => {
        resolveStream = r;
      });
    });

    render(<MemoryRouter initialEntries={['/agent?workspace=ws_a']}><WorkspacePage /></MemoryRouter>);
    const stopBtn = await screen.findByRole('button', { name: '停止运行' });
    fireEvent.click(stopBtn);

    await waitFor(() => expect(workspaceApi.cancelRun).toHaveBeenCalledWith('ws_a', 'run_live'));
    const continueBtn = await screen.findByRole('button', { name: /继续执行/ });
    expect(screen.getByText('已停止')).toBeInTheDocument();

    fireEvent.click(continueBtn);
    await waitFor(() =>
      expect(workspaceApi.streamRun).toHaveBeenCalledWith(
        'ws_a',
        expect.objectContaining({ question: '深度分析仓库', replace_run_id: 'run_live' }),
        expect.any(Function),
        expect.any(AbortSignal),
      ),
    );
    // 流式执行期间原地替换已停止轮次，不能再生成第二条重复的用户提问气泡
    expect(screen.getAllByText('深度分析仓库')).toHaveLength(1);
    resolveStream();
  });

  it('resumes from LangGraph checkpoint when available instead of restarting from scratch', async () => {
    vi.mocked(workspaceApi.listRuns).mockResolvedValue([
      {
        id: 'run_cp',
        question: '整理深度研究报告',
        created_at: '2026-12-05',
        status: 'failed',
        error_code: 'SERVICE_RESTARTED_RESUMABLE',
        answer: '',
        error_message: '服务重启中断，可点击继续执行从断点恢复',
        artifacts: [],
        evidences: [],
        steps_used: 3,
      },
    ] as never);
    vi.mocked(workspaceApi.getRunCheckpoint).mockResolvedValue({
      available: true,
      run_id: 'run_cp',
      steps_used: 3,
    } as never);
    vi.mocked(workspaceApi.resumeRun).mockResolvedValue({
      id: 'run_cp',
      status: 'succeeded',
      answer: '已从断点恢复并完成整理',
    } as never);

    render(<MemoryRouter initialEntries={['/agent?workspace=ws_a']}><WorkspacePage /></MemoryRouter>);
    const continueBtn = await screen.findByRole('button', { name: /继续执行/ });
    fireEvent.click(continueBtn);

    await waitFor(() =>
      expect(workspaceApi.getRunCheckpoint).toHaveBeenCalledWith('ws_a', 'run_cp'),
    );
    await waitFor(() =>
      expect(workspaceApi.resumeRun).toHaveBeenCalledWith(
        'ws_a',
        'run_cp',
        'auto',
        expect.any(AbortSignal),
      ),
    );
    expect(workspaceApi.streamRun).not.toHaveBeenCalled();
  });
});
