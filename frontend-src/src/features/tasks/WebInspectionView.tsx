import React, { useEffect, useState } from 'react';
import { tasksApi } from '../../api';
import type { Artifact, TaskRecord } from '../../types';
import { getTaskSummary, INSPECTION_VERDICT_LABELS } from './constants';
import { TaskChatPanel } from './TaskChatPanel';

interface InspectionIssue {
  id: string;
  check: string;
  level: string;
  message: string;
  expected?: string;
  actual?: string;
  evidence?: string;
}

export function normalizeIssueVerdict(level: string): string {
  const value = String(level || '').trim();
  if (value === '严重') return 'FAIL';
  if (value === '提示') return 'WARN';
  if (value === 'PASS' || value === 'FAIL' || value === 'WARN' || value === 'ERROR' || value === 'NA') {
    return value;
  }
  return 'WARN';
}

interface InspectionCheckItem {
  id: string;
  label: string;
  status: string;
  reason?: string;
  evidence?: string;
  data?: unknown;
}

export interface WebInspectionViewProps {
  task: TaskRecord;
  onPreviewArtifact: (artifact: Artifact) => void;
  onRerunWithConfig: (task: TaskRecord) => void;
  renderSteps: () => React.ReactNode;
  renderArtifactList: (artifacts: Artifact[]) => React.ReactNode;
}

type InspectionTab = 'overview' | 'checks' | 'screenshots' | 'artifacts';

const INSPECTION_SUGGESTIONS = [
  '哪个问题应该优先处理？',
  '当前有哪些没有检查到？',
  '帮我整理开发问题清单。',
];

export const WebInspectionView: React.FC<WebInspectionViewProps> = ({
  task,
  onPreviewArtifact,
  onRerunWithConfig,
  renderSteps,
  renderArtifactList,
}) => {
  const [activeTab, setActiveTab] = useState<InspectionTab>('overview');
  const [focusedCheckId, setFocusedCheckId] = useState<string | null>(null);
  const [draftPrompt, setDraftPrompt] = useState<{ text: string; seq: number } | null>(null);

  useEffect(() => {
    setActiveTab('overview');
    setFocusedCheckId(null);
  }, [task.id]);

  const report = getTaskSummary(task);
  const isV2 = report.report_version === 2;
  const overall = String(report.overall || '');
  const counts = (report.counts || {}) as Record<string, number>;
  const selectedChecks = Array.isArray(report.selected_checks) ? report.selected_checks : [];
  const issues = (Array.isArray(report.issues) ? report.issues : []) as InspectionIssue[];
  const checks = (Array.isArray(report.checks) ? report.checks : []) as InspectionCheckItem[];
  const screenshots = task.artifacts.filter((a) => a.content_type?.startsWith('image/'));

  const askAi = (question: string) => {
    setDraftPrompt((prev) => ({ text: question, seq: (prev?.seq ?? 0) + 1 }));
  };

  const focusCheck = (checkId: string) => {
    setActiveTab('checks');
    setFocusedCheckId(checkId);
    setTimeout(() => {
      document.getElementById(`inspect-check-${checkId}`)?.scrollIntoView({
        block: 'nearest',
        behavior: 'smooth',
      });
    }, 0);
  };

  const reportArtifacts = task.artifacts.filter((a) =>
    ['acceptance.json', 'inspection-report.md', 'issues.csv'].includes(a.filename),
  );
  const detailArtifacts = task.artifacts.filter(
    (a) =>
      !a.content_type?.startsWith('image/') &&
      !['acceptance.json', 'inspection-report.md', 'issues.csv'].includes(a.filename),
  );

  return (
    <div className="tp-workspace-grid" data-testid="web-inspection-view">
      <div className="tp-workspace-main">
        {/* Verdict Header Card */}
        <section className="tp-card" data-verdict={isV2 ? overall : undefined}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <h3 style={{ margin: 0 }}>
                {isV2 ? `所选检查：${INSPECTION_VERDICT_LABELS[overall] || '等待结果'}` : '旧版标题检查'}
              </h3>
              {isV2 && overall && (
                <span className="tp-verdict-badge" data-verdict={overall}>
                  {overall} · {INSPECTION_VERDICT_LABELS[overall] || overall}
                </span>
              )}
              {!isV2 && typeof report.passed === 'boolean' && (
                <span className="tp-verdict-badge" data-verdict={report.passed ? 'PASS' : 'FAIL'}>
                  {report.passed ? 'PASS · 通过' : 'FAIL · 未通过'}
                </span>
              )}
            </div>

            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              {task.artifacts.length > 0 && (
                <a className="tp-btn small" href={tasksApi.taskArchiveUrl(task.id)} download>
                  下载全部产物
                </a>
              )}
              <button
                type="button"
                className="tp-btn small"
                onClick={() => onRerunWithConfig(task)}
              >
                按原配置重跑
              </button>
            </div>
          </div>

          {isV2 ? (
            <>
              <p className="tp-note" style={{ color: 'var(--ink)', marginTop: 8 }}>
                所选 {selectedChecks.length} 类 · 通过 {counts.PASS || 0} · 未通过 {counts.FAIL || 0} · 需关注{' '}
                {counts.WARN || 0} · 未完成 {counts.ERROR || 0} · 不适用 {counts.NA || 0}
              </p>
              {Boolean(report.coverage) && <p className="tp-note">{String(report.coverage)}</p>}
            </>
          ) : (
            <>
              <p className="tp-note" style={{ color: 'var(--ink)', marginTop: 8 }}>
                {String(report.message || '任务正在执行。旧任务仅验证标题，不代表七类检查通过。')}
              </p>
              <dl className="tp-kv-grid">
                <div className="tp-kv-item">
                  <dt>预期标题</dt>
                  <dd>{String(report.expected_title || task.params?.expected_title || '-')}</dd>
                </div>
                <div className="tp-kv-item">
                  <dt>实际标题</dt>
                  <dd>{String(report.actual_title || '-')}</dd>
                </div>
                <div className="tp-kv-item">
                  <dt>页面状态</dt>
                  <dd>{report.http_status ? `HTTP ${String(report.http_status)}` : '未获取'}</dd>
                </div>
              </dl>
            </>
          )}

          {task.error_message && <p className="tp-error-text">{task.error_message}</p>}
        </section>

        {/* Tabs */}
        <div className="tp-detail-tabs" role="tablist" aria-label="网页检查详情标签页">
          {(
            [
              ['overview', '总览'],
              ['checks', `检查项 (${checks.length})`],
              ['screenshots', `截图 (${screenshots.length})`],
              ['artifacts', `产物 (${task.artifacts.length})`],
            ] as Array<[InspectionTab, string]>
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={activeTab === id}
              className={`tp-detail-tab ${activeTab === id ? 'is-active' : ''}`}
              onClick={() => setActiveTab(id)}
            >
              {label}
            </button>
          ))}
        </div>

        {/* Tab Panels */}
        {activeTab === 'overview' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <h4 style={{ margin: 0 }}>问题清单</h4>
            {issues.length > 0 ? (
              issues.map((issue) => {
                const verdict = normalizeIssueVerdict(issue.level);
                return (
                  <section key={issue.id} className="tp-card" data-verdict={verdict}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <span className="tp-verdict-badge" data-verdict={verdict}>
                        {issue.level}
                      </span>
                      <strong>
                        [{issue.id}] {issue.message}
                      </strong>
                    </div>
                    <p className="tp-note">
                      级别：{INSPECTION_VERDICT_LABELS[issue.level] || issue.level}
                      {issue.evidence ? ` · 证据：${issue.evidence}` : ''}
                    </p>
                    {(issue.expected || issue.actual) && (
                      <dl className="tp-kv-grid" style={{ marginTop: 6, marginBottom: 8 }}>
                        {issue.expected && (
                          <div className="tp-kv-item">
                            <dt>预期</dt>
                            <dd>{issue.expected}</dd>
                          </div>
                        )}
                        {issue.actual && (
                          <div className="tp-kv-item">
                            <dt>实际</dt>
                            <dd>{issue.actual}</dd>
                          </div>
                        )}
                      </dl>
                    )}
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                      <button type="button" className="tp-btn small" onClick={() => focusCheck(issue.check)}>
                        查看检查证据
                      </button>
                      <button
                        type="button"
                        className="tp-btn small"
                        onClick={() => askAi(`请解释 [${issue.id}]，区分证据和推测，并说明优先级。`)}
                      >
                        询问 AI
                      </button>
                    </div>
                  </section>
                );
              })
            ) : (
              <p className="tp-note">
                {isV2
                  ? '本次报告没有记录问题；请同时核对未完成项与检查范围。'
                  : '旧版任务请在产物中查看 acceptance.json。'}
              </p>
            )}

            <section className="tp-card">
              <h4>检查环境</h4>
              <pre className="tp-inspection-data">{JSON.stringify(report.environment || {}, null, 2)}</pre>
            </section>
          </div>
        )}

        {activeTab === 'checks' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {checks.length === 0 ? (
              <p className="tp-note">暂无分项检查记录。</p>
            ) : (
              checks.map((item) => {
                const artifact = task.artifacts.find((a) => a.filename === item.evidence);
                const isOpen = item.status !== 'PASS' || focusedCheckId === item.id;
                return (
                  <details
                    key={item.id}
                    id={`inspect-check-${item.id}`}
                    className="tp-card"
                    data-verdict={item.status}
                    open={isOpen}
                  >
                    <summary style={{ cursor: 'pointer', fontWeight: 600, display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span>{item.label}</span>
                      <span className="tp-verdict-badge" data-verdict={item.status}>
                        {item.status} · {INSPECTION_VERDICT_LABELS[item.status] || item.status}
                      </span>
                    </summary>
                    {item.reason && <p className="tp-note" style={{ color: 'var(--ink)' }}>{item.reason}</p>}
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 8 }}>
                      {artifact && (
                        <button type="button" className="tp-btn small" onClick={() => onPreviewArtifact(artifact)}>
                          预览原始证据
                        </button>
                      )}
                      <button
                        type="button"
                        className="tp-btn small"
                        onClick={() => askAi(`请解释检查项 ${item.id} ${item.label}，引用证据。`)}
                      >
                        就此问题询问 AI
                      </button>
                    </div>
                    <pre className="tp-inspection-data">{JSON.stringify(item.data ?? {}, null, 2)}</pre>
                  </details>
                );
              })
            )}
          </div>
        )}

        {activeTab === 'screenshots' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {screenshots.length === 0 ? (
              <p className="tp-note">没有可用截图；请查看任务报告中的证据缺失原因。</p>
            ) : (
              screenshots.map((shot) => (
                <section key={shot.id} className="tp-card">
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                    <h4 style={{ margin: 0 }}>{shot.filename}</h4>
                    <button type="button" className="tp-btn small" onClick={() => onPreviewArtifact(shot)}>
                      点击放大 / 下载
                    </button>
                  </div>
                  <img
                    className="tp-inspection-screenshot"
                    src={tasksApi.artifactDownloadUrl(shot.id, true)}
                    alt={shot.filename}
                    onClick={() => onPreviewArtifact(shot)}
                  />
                </section>
              ))
            )}
          </div>
        )}

        {activeTab === 'artifacts' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {reportArtifacts.length > 0 && (
              <section className="tp-card">
                <h4>报告</h4>
                {renderArtifactList(reportArtifacts)}
              </section>
            )}
            {screenshots.length > 0 && (
              <section className="tp-card">
                <h4>截图</h4>
                {renderArtifactList(screenshots)}
              </section>
            )}
            {detailArtifacts.length > 0 && (
              <section className="tp-card">
                <h4>详细记录</h4>
                {renderArtifactList(detailArtifacts)}
              </section>
            )}
            {task.artifacts.length === 0 && <p className="tp-note">暂无产物</p>}
          </div>
        )}

        {task.steps.length > 0 && (
          <details className="tp-card">
            <summary style={{ cursor: 'pointer', fontWeight: 600 }}>
              执行步骤（{task.steps.length}）
            </summary>
            <div style={{ marginTop: 10 }}>{renderSteps()}</div>
          </details>
        )}
      </div>

      <aside className="tp-workspace-side">
        <TaskChatPanel
          task={task}
          title="AI 检查助手"
          placeholder="针对本次检查结果提问"
          suggestions={INSPECTION_SUGGESTIONS}
          draftPrompt={draftPrompt}
          onJumpInspectionCheck={focusCheck}
        />
      </aside>
    </div>
  );
};
