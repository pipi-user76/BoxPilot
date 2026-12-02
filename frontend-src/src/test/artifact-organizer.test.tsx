import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ArtifactOrganizer } from '../features/workspace/ArtifactOrganizer';
import type { AgentArtifactRecord, AgentRunRecord } from '../types';

function makeRun(id: string, question: string, createdAt: string): AgentRunRecord {
  return {
    id,
    workspace_id: 'ws_1',
    owner_id: 'u_1',
    conversation_id: 'default',
    question,
    status: 'succeeded',
    answer: 'done',
    activated_skills: [],
    steps_used: 1,
    soft_budget_triggered: false,
    model_used: 'test',
    token_usage: {},
    evidences: [],
    artifacts: [],
    events: [],
    created_at: createdAt,
  };
}

function makeArtifact(
  id: string,
  runId: string,
  filename: string,
  kind: string,
  createdAt: string,
  pinned = false,
): AgentArtifactRecord {
  return {
    id,
    workspace_id: 'ws_1',
    run_id: runId,
    owner_id: 'u_1',
    filename,
    relative_path: `exports/${runId}/${id}_${filename}`,
    mime: kind === 'markdown' ? 'text/markdown' : 'application/octet-stream',
    size_bytes: 256,
    sha256: `sha_${id}`,
    kind,
    pinned,
    created_at: createdAt,
  };
}

describe('ArtifactOrganizer', () => {
  const runs = [
    makeRun('run_1', '初版销售分析', '2026-12-01T10:00:00Z'),
    makeRun('run_2', '补充华东区域分析', '2026-12-01T11:00:00Z'),
  ];

  const artifacts = [
    makeArtifact('art_r1_md', 'run_1', 'report.md', 'markdown', '2026-12-01T10:01:00Z'),
    makeArtifact('art_r1_csv', 'run_1', 'detail.csv', 'csv', '2026-12-01T10:02:00Z'),
    makeArtifact('art_r2_md', 'run_2', 'report.md', 'markdown', '2026-12-01T11:01:00Z'),
    makeArtifact('art_r2_chart', 'run_2', 'summary.json', 'file', '2026-12-01T11:01:30Z'),
    makeArtifact('art_r2_log', 'run_2', 'test.log', 'file', '2026-12-01T11:02:00Z'),
  ];

  it('defaults to round view focusing on the latest run and separates primary vs process artifacts', () => {
    const onSelect = vi.fn();
    const onTogglePin = vi.fn();
    render(
      <ArtifactOrganizer
        artifacts={artifacts}
        runs={runs}
        onSelect={onSelect}
        onTogglePin={onTogglePin}
      />,
    );

    // 默认按轮次视图，最新第 2 轮展开，较早第 1 轮折叠
    const round2Btn = screen.getByRole('button', { name: /第 2 轮/ });
    const round1Btn = screen.getByRole('button', { name: /第 1 轮/ });
    expect(round2Btn).toHaveAttribute('aria-expanded', 'true');
    expect(round1Btn).toHaveAttribute('aria-expanded', 'false');

    // 最新轮次主交付物直接可见，过程产物折叠在 details 中
    expect(screen.getByText('交互式图表看板')).toBeInTheDocument();
    expect(screen.getByText('主交付物（2）')).toBeInTheDocument();
    const processSummary = screen.getByText('过程与数据产物（1）');
    expect(processSummary.closest('details')).not.toHaveAttribute('open');

    // 展开第 1 轮可以看到其产物
    fireEvent.click(round1Btn);
    expect(round1Btn).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText(/detail\.csv/)).toBeInTheDocument();
  });

  it('stacks same-filename artifacts by version in type view and expands historical versions', () => {
    const onSelect = vi.fn();
    const onTogglePin = vi.fn();
    render(
      <ArtifactOrganizer
        artifacts={artifacts}
        runs={runs}
        onSelect={onSelect}
        onTogglePin={onTogglePin}
      />,
    );

    fireEvent.click(screen.getByRole('tab', { name: '按类型' }));

    // report.md 有 2 个版本，默认显示最新 v2 及“历史版本（1）”折叠按钮
    expect(screen.getByText('v2')).toBeInTheDocument();
    const historyBtn = screen.getByRole('button', { name: '历史版本（1）' });
    expect(historyBtn).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('v1')).not.toBeInTheDocument();

    // 展开历史版本后可看到并点击 v1
    fireEvent.click(historyBtn);
    expect(historyBtn).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('v1')).toBeInTheDocument();
    const historyWrap = screen.getByLabelText('report.md 历史版本');
    fireEvent.click(within(historyWrap).getByRole('button', { name: /第 1 轮/ }));
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ id: 'art_r1_md' }));
  });

  it('displays pinned artifacts in a dedicated top section and triggers pin toggle callback', () => {
    const onSelect = vi.fn();
    const onTogglePin = vi.fn();
    const withPinned = artifacts.map((a) =>
      a.id === 'art_r2_md' ? { ...a, pinned: true } : a,
    );
    render(
      <ArtifactOrganizer
        artifacts={withPinned}
        runs={runs}
        onSelect={onSelect}
        onTogglePin={onTogglePin}
      />,
    );

    const pinnedSection = screen.getByRole('region', { name: '置顶定稿' });
    expect(within(pinnedSection).getByText('置顶定稿（1）')).toBeInTheDocument();
    expect(within(pinnedSection).getByText(/report\.md/)).toBeInTheDocument();

    // 取消置顶
    fireEvent.click(within(pinnedSection).getByRole('button', { name: '取消置顶 分析报告' }));
    expect(onTogglePin).toHaveBeenCalledWith(expect.objectContaining({ id: 'art_r2_md', pinned: true }));
  });
});
