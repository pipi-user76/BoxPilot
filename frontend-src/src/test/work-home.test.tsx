import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { vi } from 'vitest';
import * as client from '../api/client';
import { ConversationHistory } from '../components/ConversationHistory';
import { WorkHomePage } from '../pages/WorkHomePage';
import { kbApi, workspaceApi } from '../api';
import { pendingKey, shouldAutoUnbindCard } from '../features/workspace/StartConversation';

it('creates an independent session, updates sidebar history immediately, uploads sources, and hands off the prompt', async () => {
  vi.spyOn(workspaceApi, 'list').mockResolvedValue([]);
  const create = vi.spyOn(workspaceApi, 'create').mockResolvedValue({ id: 'ws_new', name: '分析数据并交付报告' } as never);
  const upload = vi.spyOn(workspaceApi, 'uploadResource').mockResolvedValue({ id: 'file1' } as never);
  render(
    <MemoryRouter>
      <ConversationHistory />
      <Routes>
        <Route path="/" element={<WorkHomePage />} />
        <Route path="/agent" element={<div>任务执行页</div>} />
      </Routes>
    </MemoryRouter>,
  );
  expect(screen.getByText('快捷任务')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('任务提示词'), { target: { value: '分析数据并交付报告' } });
  const file = new File(['value\n1'], 'data.csv');
  fireEvent.change(screen.getByLabelText('添加会话资料'), { target: { files: [file] } });
  fireEvent.click(screen.getByRole('button', { name: /开始执行/ }));
  expect(await screen.findByText('任务执行页')).toBeInTheDocument();
  expect(await screen.findByRole('link', { name: '分析数据并交付报告' })).toHaveAttribute('href', '/agent?workspace=ws_new');
  expect(create).toHaveBeenCalledTimes(1);
  expect(upload).toHaveBeenCalledWith('ws_new', file);
  expect(JSON.parse(sessionStorage.getItem(pendingKey('ws_new'))!).prompt).toBe('分析数据并交付报告');
  sessionStorage.clear(); vi.restoreAllMocks();
});

it('retains input when session creation fails', async () => {
  vi.spyOn(workspaceApi, 'create').mockRejectedValue(new Error('创建失败'));
  render(<MemoryRouter><WorkHomePage /></MemoryRouter>);
  fireEvent.change(screen.getByLabelText('任务提示词'), { target: { value: '研究任务' } });
  fireEvent.click(screen.getByRole('button', { name: /开始执行/ }));
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('创建失败'));
  expect(screen.getByLabelText('任务提示词')).toHaveValue('研究任务');
  vi.restoreAllMocks();
});


it('saves card configuration to the backend and fills the composer without executing', async () => {
  const create = vi.spyOn(workspaceApi, 'create').mockResolvedValue({ id: 'ws_card' } as never);
  const save = vi.spyOn(client, 'apiRequest').mockResolvedValue({ draft_id: 'draft_1', capability: 'WEB_COMPARE', prompt: '请按已配置维度比较两个网页。' });
  render(<MemoryRouter><Routes><Route path="/" element={<WorkHomePage />} /><Route path="/agent" element={<div>卡片执行会话</div>} /></Routes></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: /多网页对比/ }));
  fireEvent.change(screen.getByPlaceholderText(/example.com\/a/), { target: { value: 'https://example.com/a\nhttps://example.com/b' } });
  fireEvent.click(screen.getByRole('button', { name: '保存并填入对话框' }));
  await waitFor(() => expect(screen.getByLabelText('任务提示词')).toHaveValue('请按已配置维度比较两个网页。'));
  expect(save).toHaveBeenCalledWith('/work-drafts', expect.objectContaining({ method: 'POST', body: expect.objectContaining({ workflows: [expect.objectContaining({ task_type: 'WEB_COMPARE', params: expect.objectContaining({ urls: ['https://example.com/a', 'https://example.com/b'] }) })] }) }));
  expect(create).not.toHaveBeenCalled();
  expect(screen.getByText('任务卡片已保存并同步后端')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('任务提示词'), { target: { value: '请按已配置维度比较两个网页，并重点补充价格差异。' } });
  expect(screen.getByText(/已绑定任务卡片（发送时先执行卡片配置，再结合新提示词解读）/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '解除绑定' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /开始执行/ }));
  expect(await screen.findByText('卡片执行会话')).toBeInTheDocument();
  expect(JSON.parse(sessionStorage.getItem(pendingKey('ws_card'))!).draftId).toBe('draft_1');
  sessionStorage.clear(); vi.restoreAllMocks();
});

it('uses a single + button restricted to text documents and rejects binary files', () => {
  render(<MemoryRouter><WorkHomePage /></MemoryRouter>);
  expect(screen.queryByRole('button', { name: /导入提示词|上传提示词/ })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '上传文本资料' })).toHaveTextContent('+');
  const bad = new File(['bin'], 'demo.exe', { type: 'application/octet-stream' });
  fireEvent.change(screen.getByLabelText('添加会话资料'), { target: { files: [bad] } });
  expect(screen.getByRole('alert')).toHaveTextContent(/仅支持 PDF \/ TXT/);
});

it('keeps web digest, compare, and deep research cards distinct without dead tag inputs', () => {
  render(<MemoryRouter><WorkHomePage /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: /网页整理/ }));
  expect(screen.queryByRole('button', { name: /多页对比/ })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /有界深度研究/ })).not.toBeInTheDocument();
  expect(screen.queryByPlaceholderText(/输入标签后回车/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '关闭任务卡片' }));

  fireEvent.click(screen.getByRole('button', { name: /深度研究/ }));
  expect(screen.getByText('有界深度研究配置')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /单页整理/ })).not.toBeInTheDocument();
  expect(screen.queryByPlaceholderText(/输入标签后回车/)).not.toBeInTheDocument();
});

it('filters historical sessions via search input and recommends relevant KBs on prompt entry', async () => {
  vi.spyOn(workspaceApi, 'list').mockResolvedValue([
    { id: 'ws_1', name: '华东销售复盘' },
    { id: 'ws_2', name: '竞品调研总结' },
  ] as never);
  vi.spyOn(kbApi, 'list').mockResolvedValue([
    { id: 'kb_sales', name: '销售知识库', note: '' },
    { id: 'kb_comp', name: '竞品分析库', note: '' },
  ] as never);
  vi.spyOn(kbApi, 'getDefaults').mockResolvedValue({ kb_ids: ['kb_sales'] });
  vi.spyOn(kbApi, 'recommend').mockResolvedValue([
    { id: 'kb_comp', name: '竞品分析库', note: '', score: 10, reason: '命中知识库名称「竞品分析库」' },
  ]);
  const bindSpy = vi
    .spyOn(workspaceApi, 'updateKnowledgeBindings')
    .mockResolvedValue({ kb_ids: ['kb_sales', 'kb_comp'], auto_archive_pinned: false, auto_archive_kb_id: '' });
  vi.spyOn(workspaceApi, 'create').mockResolvedValue({ id: 'ws_kb_linked', name: '竞品定价对比' } as never);

  render(
    <MemoryRouter initialEntries={['/work']}>
      <ConversationHistory />
      <Routes>
        <Route path="/work" element={<WorkHomePage />} />
        <Route path="/agent" element={<div>工作台</div>} />
      </Routes>
    </MemoryRouter>,
  );

  // 搜索过滤历史会话
  expect(await screen.findByRole('link', { name: '华东销售复盘' })).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('搜索历史会话'), { target: { value: '竞品' } });
  expect(screen.queryByRole('link', { name: '华东销售复盘' })).not.toBeInTheDocument();
  expect(screen.getByRole('link', { name: '竞品调研总结' })).toBeInTheDocument();

  // 默认知识库已关联，输入提示词后自动推荐相关知识库
  expect(await screen.findByText('销售知识库')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('任务提示词'), { target: { value: '竞品定价对比' } });
  const recBtn = await screen.findByRole('button', { name: /\+ 竞品分析库/ });
  fireEvent.click(recBtn);

  fireEvent.click(screen.getByRole('button', { name: /开始执行/ }));
  expect(await screen.findByText('工作台')).toBeInTheDocument();
  expect(bindSpy).toHaveBeenCalledWith('ws_kb_linked', { kb_ids: ['kb_sales', 'kb_comp'] });
  sessionStorage.clear();
  vi.restoreAllMocks();
});

it('auto-unbinds stale task card when prompt target is replaced or cleared, and supports one-click restore', async () => {
  expect(shouldAutoUnbindCard('整理网页 https://a.example.com', '整理网页 https://a.example.com，重点提取价格')).toBe(false);
  expect(shouldAutoUnbindCard('整理网页 https://a.example.com', '整理网页 https://b.example.com')).toBe(true);
  expect(shouldAutoUnbindCard('对比 example.com 与 demo.org', '帮我写一份季度产品复盘大纲')).toBe(true);

  vi.spyOn(workspaceApi, 'create').mockResolvedValue({ id: 'ws_unbound' } as never);
  vi.spyOn(client, 'apiRequest').mockResolvedValue({
    draft_id: 'draft_old',
    capability: 'WEB_DIGEST',
    prompt: '整理网页 https://a.example.com',
  });
  render(
    <MemoryRouter>
      <Routes>
        <Route path="/" element={<WorkHomePage />} />
        <Route path="/agent" element={<div>执行页</div>} />
      </Routes>
    </MemoryRouter>,
  );

  fireEvent.click(screen.getByRole('button', { name: /网页整理/ }));
  fireEvent.change(screen.getByPlaceholderText('https://example.com'), { target: { value: 'https://a.example.com' } });
  fireEvent.click(screen.getByRole('button', { name: '保存并填入对话框' }));
  await waitFor(() => expect(screen.getByLabelText('任务提示词')).toHaveValue('整理网页 https://a.example.com'));

  // 彻底更换目标网址 -> 自动解除旧卡片绑定并出现可恢复提示
  fireEvent.change(screen.getByLabelText('任务提示词'), { target: { value: '整理网页 https://b.example.com' } });
  expect(screen.getByRole('status')).toHaveTextContent('已自动解除旧任务卡片绑定');
  expect(screen.queryByText('任务卡片已保存并同步后端')).not.toBeInTheDocument();

  // 一键恢复绑定后重新携带旧 draftId；再次移除后发送不含 draftId
  fireEvent.click(screen.getByRole('button', { name: '恢复绑定' }));
  expect(screen.getByRole('button', { name: '解除绑定' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '解除绑定' }));
  fireEvent.click(screen.getByRole('button', { name: /开始执行/ }));
  expect(await screen.findByText('执行页')).toBeInTheDocument();
  expect(JSON.parse(sessionStorage.getItem(pendingKey('ws_unbound'))!).draftId).toBeUndefined();
  sessionStorage.clear();
  vi.restoreAllMocks();
});

it('stacks multiple task cards without overwriting previous prompts and sends all draftIds', async () => {
  vi.spyOn(workspaceApi, 'create').mockResolvedValue({ id: 'ws_multi' } as never);
  let draftCalls = 0;
  vi.spyOn(client, 'apiRequest').mockImplementation(async (path) => {
    if (path === '/work-drafts') {
      draftCalls += 1;
      return draftCalls === 1
        ? {
            draft_id: 'draft_web',
            capability: 'WEB_DIGEST',
            prompt: '整理网页 https://a.example.com',
          }
        : {
            draft_id: 'draft_repo',
            capability: 'REPO_CHECK',
            prompt: '检查仓库 https://github.com/demo/app 并生成架构导读',
          };
    }
    return [] as never;
  });

  render(
    <MemoryRouter>
      <Routes>
        <Route path="/" element={<WorkHomePage />} />
        <Route path="/agent" element={<div>多任务执行页</div>} />
      </Routes>
    </MemoryRouter>,
  );

  // 第一张卡片：网页整理
  fireEvent.click(screen.getByRole('button', { name: /网页整理/ }));
  fireEvent.change(screen.getByPlaceholderText('https://example.com'), {
    target: { value: 'https://a.example.com' },
  });
  fireEvent.click(screen.getByRole('button', { name: '保存并填入对话框' }));
  await waitFor(() =>
    expect(screen.getByLabelText('任务提示词')).toHaveValue('整理网页 https://a.example.com'),
  );

  // 第二张卡片：代码仓库（必须叠加，不能顶替第一张）
  fireEvent.click(screen.getByRole('button', { name: /代码仓库/ }));
  fireEvent.change(screen.getByPlaceholderText(/github\.com/), {
    target: { value: 'https://github.com/demo/app' },
  });
  fireEvent.click(screen.getByRole('button', { name: '保存并填入对话框' }));
  await waitFor(() =>
    expect(screen.getByLabelText('任务提示词')).toHaveValue(
      '整理网页 https://a.example.com\n检查仓库 https://github.com/demo/app 并生成架构导读',
    ),
  );
  expect(screen.getByText(/已编排 2 张任务卡片/)).toBeInTheDocument();

  // 发送后同时携带两张卡片的 draftIds
  fireEvent.click(screen.getByRole('button', { name: /开始执行/ }));
  expect(await screen.findByText('多任务执行页')).toBeInTheDocument();
  const pending = JSON.parse(sessionStorage.getItem(pendingKey('ws_multi'))!);
  expect(pending.draftIds).toEqual(['draft_web', 'draft_repo']);
  expect(pending.prompt).toContain('整理网页 https://a.example.com');
  expect(pending.prompt).toContain('检查仓库 https://github.com/demo/app 并生成架构导读');

  sessionStorage.clear();
  vi.restoreAllMocks();
});
