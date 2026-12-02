import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { vi } from 'vitest';
import * as client from '../api/client';
import { WorkHomePage } from '../pages/WorkHomePage';
import { workspaceApi } from '../api';
import { pendingKey } from '../features/workspace/StartConversation';

it('creates an independent session, uploads sources, then hands off the prompt for execution', async () => {
  const create = vi.spyOn(workspaceApi, 'create').mockResolvedValue({ id: 'ws_new' } as never);
  const upload = vi.spyOn(workspaceApi, 'uploadResource').mockResolvedValue({ id: 'file1' } as never);
  render(<MemoryRouter><Routes><Route path="/" element={<WorkHomePage />} /><Route path="/agent" element={<div>任务执行页</div>} /></Routes></MemoryRouter>);
  expect(screen.getByText('快捷任务')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('任务提示词'), { target: { value: '分析数据并交付报告' } });
  const file = new File(['value\n1'], 'data.csv');
  fireEvent.change(screen.getByLabelText('添加会话资料'), { target: { files: [file] } });
  fireEvent.click(screen.getByRole('button', { name: /开始执行/ }));
  expect(await screen.findByText('任务执行页')).toBeInTheDocument();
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
  fireEvent.click(screen.getByRole('button', { name: /开始执行/ }));
  expect(await screen.findByText('卡片执行会话')).toBeInTheDocument();
  expect(JSON.parse(sessionStorage.getItem(pendingKey('ws_card'))!).draftId).toBe('draft_1');
  sessionStorage.clear(); vi.restoreAllMocks();
});
