import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { RunProgress } from '../features/workspace/RunProgress';

describe('public execution progress', () => {
  it('shows the Skill, actual program step and duration without raw tool JSON', () => {
    render(<RunProgress running startedAt={Date.now()} events={[
      { event: 'skill_activated', data: { skill: 'repo-wiki-guide' } },
      { event: 'tool_call', data: { step: 1, name: 'execute_workflow', arguments: { task_type: 'REPO_CHECK', params: { token: 'never-render' } } } },
      { event: 'execution_progress', data: { task_id: 't1', step_id: 's1', message: '准备测试环境', status: 'RUNNING' } },
      { event: 'execution_progress', data: { task_id: 't1', step_id: 's1', message: '准备测试环境', status: 'SUCCESS', duration_ms: 2500 } },
    ]} />);
    expect(screen.getByText('Skill · 仓库架构导读')).toBeInTheDocument();
    expect(screen.getByText(/仓库分析 Skill · 调用执行程序/)).toBeInTheDocument();
    expect(screen.getByText(/2.5 秒/)).toBeInTheDocument();
    expect(screen.queryByText('never-render')).not.toBeInTheDocument();
    expect(screen.queryByText('执行专业流程')).not.toBeInTheDocument();
    expect(screen.getByText('已用 0 秒')).toBeInTheDocument();
  });

  it('displays tool names and safe command previews during execution', () => {
    render(<RunProgress running startedAt={Date.now()} events={[
      { event: 'tool_call', data: { step: 1, name: 'exec_python', arguments: { code: 'import pandas as pd\ndf = pd.read_csv("sales.csv")' } } },
      { event: 'tool_call', data: { step: 2, name: 'read_file', arguments: { filename: 'report.md', start_line: 1, end_line: 40 } } },
    ]} />);
    expect(screen.getByText('exec_python')).toBeInTheDocument();
    expect(screen.getByText(/python -c "import pandas as pd/)).toBeInTheDocument();
    expect(screen.getByText('read_file')).toBeInTheDocument();
    expect(screen.getByText('read_file report.md:1-40')).toBeInTheDocument();
    expect(screen.getAllByLabelText('步骤运行中').length).toBeGreaterThanOrEqual(2);
  });

  it('shows a queued banner while waiting for the shared sandbox lock and clears it once acquired', () => {
    const { rerender } = render(
      <RunProgress
        running
        startedAt={Date.now()}
        events={[
          {
            event: 'execution_progress',
            data: {
              task_id: 't2',
              step_id: 'sandbox-queue',
              stage: 'queue',
              status: 'QUEUED',
              message: '其他会话正在使用沙箱，当前已进入排队（前方 1 个任务），轮到后将自动执行…',
            },
          },
        ]}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('排队中');
    expect(screen.getByRole('status')).toHaveTextContent('前方 1 个任务');

    rerender(
      <RunProgress
        running
        startedAt={Date.now()}
        events={[
          {
            event: 'execution_progress',
            data: {
              task_id: 't2',
              step_id: 'sandbox-queue',
              stage: 'queue',
              status: 'QUEUED',
              message: '其他会话正在使用沙箱，当前已进入排队（前方 1 个任务），轮到后将自动执行…',
            },
          },
          {
            event: 'execution_progress',
            data: {
              task_id: 't2',
              step_id: 'sandbox-queue',
              stage: 'queue',
              status: 'SUCCESS',
              message: '已获取沙箱执行资源，开始执行任务',
            },
          },
        ]}
      />,
    );
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});
