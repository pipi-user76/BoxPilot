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
});
