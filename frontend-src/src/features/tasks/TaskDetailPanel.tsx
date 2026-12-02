import React, { useEffect, useState } from 'react';
import { tasksApi, workspaceApi } from '../../api';
import type { Artifact, TaskRecord, TaskStep } from '../../types';
import {
  artifactIcon,
  batchName,
  executionStatusLabel,
  formatSize,
  formatTime,
  getTaskSummary,
  RETRYABLE_STATUSES,
  shortId,
  STATUS_LABELS,
  STEP_DISPLAY_NAMES,
  tagColor,
  targetLabel,
  TASK_TYPE_LABELS,
} from './constants';
import { PrimaryReport } from './PrimaryReport';
import { CsvEchartsView } from './CsvEchartsView';
import { KbIngestModal, useTaskKbStatus } from './KbIngestModal';
import { TaskChatPanel } from './TaskChatPanel';
import { WebInspectionView } from './WebInspectionView';

export interface TaskDetailPanelProps {
  task: TaskRecord | null;
  loading: boolean;
  error: string | null;
  onClose: () => void;
  onCancel: (task: TaskRecord) => void;
  onRetry: (task: TaskRecord) => void;
  onRerunBatch: (task: TaskRecord) => void;
  onRerunInspection: (task: TaskRecord) => void;
  onPreviewArtifact: (artifact: Artifact) => void;
}

const StepsList: React.FC<{ steps: TaskStep[] }> = ({ steps }) => {
  if (!steps.length) return <p className="tp-note">暂无执行步骤</p>;
  return (
    <ol className="tp-step-list">
      {steps.map((step) => {
        const displayName = STEP_DISPLAY_NAMES[step.name] || step.name;
        return (
          <li key={step.id} className="tp-step-item">
            <div className="tp-step-content">
              <strong>
                {step.step_index}. {displayName}
              </strong>
              {step.error_message ? (
                <>
                  <small className="tp-error-text">{step.error_message}</small>
                  {step.output && (
                    <details className="tp-tech-details">
                      <summary>技术详情</summary>
                      <pre>{step.output}</pre>
                    </details>
                  )}
                </>
              ) : (
                step.output && <small>{step.output}</small>
              )}
            </div>
            <span className="tp-status-badge" data-status={step.status}>
              {STATUS_LABELS[step.status] || step.status}
            </span>
          </li>
        );
      })}
    </ol>
  );
};

const ArtifactListGrid: React.FC<{
  artifacts: Artifact[];
  onPreview: (artifact: Artifact) => void;
}> = ({ artifacts, onPreview }) => {
  if (!artifacts.length) return <p className="tp-note">暂无产物</p>;
  return (
    <div className="tp-artifact-grid">
      {artifacts.map((artifact) => (
        <button
          key={artifact.id}
          type="button"
          className="tp-artifact-card"
          onClick={() => onPreview(artifact)}
        >
          <span className="tp-artifact-kind">{artifactIcon(artifact.filename)}</span>
          <span className="tp-artifact-name" title={artifact.filename}>
            {artifact.title || artifact.filename}
          </span>
          <span className="tp-artifact-size">{formatSize(artifact.size_bytes)}</span>
        </button>
      ))}
    </div>
  );
};

const ResultSummaryCard: React.FC<{ task: TaskRecord }> = ({ task }) => {
  const summary = getTaskSummary(task);
  const kind = String(summary.kind || '');
  if (!kind && !task.error_code) return null;

  if (!kind && task.error_code) {
    return (
      <section className="tp-card" data-outcome="failed">
        <h3>任务失败</h3>
        <p className="tp-note">{task.error_message || '任务执行失败，请重试。'}</p>
        <dl className="tp-kv-grid">
          <div className="tp-kv-item">
            <dt>错误码</dt>
            <dd>{task.error_code}</dd>
          </div>
        </dl>
      </section>
    );
  }

  let outcome: 'passed' | 'failed' | 'neutral' = 'neutral';
  if (kind === 'web_acceptance') outcome = summary.passed ? 'passed' : 'failed';
  if (kind === 'repo_check') {
    outcome =
      summary.test_status === 'passed'
        ? 'passed'
        : summary.test_status === 'not_run'
          ? 'neutral'
          : 'failed';
  }
  if (kind === 'failure') outcome = 'failed';

  const extractionLabels: Record<string, string> = {
    structured: '结构化条目抽取',
    text: '纯文本回退',
    readability: 'Readability 去噪',
  };

  const toolchainLabels: Record<string, string> = {
    python: 'Python 项目',
    'python-unittest': 'Python 标准库测试项目',
    node: 'Node.js 项目',
    unknown: '未识别',
  };

  return (
    <section className="tp-card" data-outcome={outcome}>
      <h3>
        {kind === 'failure'
          ? String(summary.reason || '任务失败')
          : String(summary.message || '任务已完成')}
      </h3>

      {Boolean(summary.degraded) && (
        <p className="tp-note">
          {kind === 'web_compare'
            ? '模型分析暂不可用，以下为自动生成的来源摘要。'
            : '模型导读暂不可用，以下为正文统计与整理产物。'}
        </p>
      )}

      {Boolean(summary.conclusion) && (
        <div className="tp-conclusion">{String(summary.conclusion)}</div>
      )}

      <dl className="tp-kv-grid">
        {kind === 'failure' && (
          <div className="tp-kv-item">
            <dt>错误码</dt>
            <dd>{String(summary.code || 'UNKNOWN')}</dd>
          </div>
        )}
        {kind === 'web_digest' && (
          <>
            <div className="tp-kv-item">
              <dt>页面标题</dt>
              <dd>{String(summary.label || summary.title || '未获取')}</dd>
            </div>
            <div className="tp-kv-item">
              <dt>正文提取</dt>
              <dd>{extractionLabels[String(summary.extraction || '')] || 'Readability 去噪'}</dd>
            </div>
            <div className="tp-kv-item">
              <dt>正文词数</dt>
              <dd>{String(summary.words ?? 0)} 词</dd>
            </div>
            <div className="tp-kv-item">
              <dt>预计阅读</dt>
              <dd>{String(summary.reading_time_minutes ?? 1)} 分钟</dd>
            </div>
            <div className="tp-kv-item">
              <dt>页面状态</dt>
              <dd>{summary.http_status ? `HTTP ${String(summary.http_status)}` : '未获取'}</dd>
            </div>
            {Boolean(summary.item_count) && (
              <div className="tp-kv-item">
                <dt>识别条目</dt>
                <dd>{String(summary.item_count)} 条</dd>
              </div>
            )}
            {Boolean(summary.goal) && (
              <div className="tp-kv-item">
                <dt>阅读目标</dt>
                <dd>{String(summary.goal)}</dd>
              </div>
            )}
            {Boolean(summary.field_count) && (
              <div className="tp-kv-item">
                <dt>自定义字段</dt>
                <dd>
                  {String(summary.field_count)} 个 / {String(summary.field_rows ?? 0)} 行
                </dd>
              </div>
            )}
          </>
        )}
        {kind === 'web_compare' && (
          <>
            <div className="tp-kv-item">
              <dt>来源数量</dt>
              <dd>{String(summary.source_count ?? 0)} 个</dd>
            </div>
            <div className="tp-kv-item">
              <dt>对比维度</dt>
              <dd>
                {Array.isArray(summary.dimensions) && summary.dimensions.length
                  ? (summary.dimensions as string[]).join('、')
                  : '默认维度'}
              </dd>
            </div>
          </>
        )}
        {kind === 'repo_check' && (
          <>
            <div className="tp-kv-item">
              <dt>项目类型</dt>
              <dd>{toolchainLabels[String(summary.toolchain || '')] || String(summary.toolchain || '未识别')}</dd>
            </div>
            <div className="tp-kv-item">
              <dt>退出码</dt>
              <dd>{summary.exit_code !== undefined && summary.exit_code !== null ? String(summary.exit_code) : '未运行'}</dd>
            </div>
          </>
        )}
        {kind === 'mock' && (
          <div className="tp-kv-item">
            <dt>命令输出</dt>
            <dd>{String(summary.command_output || '无输出')}</dd>
          </div>
        )}
      </dl>
    </section>
  );
};

const MarkdownReportPreview: React.FC<{
  artifact: Artifact | undefined;
}> = ({ artifact }) => {
  const [content, setContent] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!artifact) {
      setContent(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    tasksApi
      .previewArtifact(artifact.id)
      .then((res) => {
        if (!cancelled && res.kind === 'text') {
          setContent(res.text || '');
        }
      })
      .catch(() => {
        if (!cancelled) setContent(null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [artifact]);

  if (!artifact) return null;
  if (loading) return <p className="tp-note">正在加载报告内容…</p>;
  if (!content) return null;

  return (
    <details className="tp-card" open>
      <summary style={{ cursor: 'pointer', fontWeight: 600 }}>报告预览（{artifact.filename}）</summary>
      <pre className="tp-preview-text" style={{ marginTop: 10, maxHeight: 340 }}>
        {content}
      </pre>
    </details>
  );
};

export const TaskDetailPanel: React.FC<TaskDetailPanelProps> = ({
  task,
  loading,
  error,
  onClose,
  onCancel,
  onRetry,
  onRerunBatch,
  onRerunInspection,
  onPreviewArtifact,
}) => {
  const [genericTab, setGenericTab] = useState<'steps' | 'artifacts'>('steps');
  const [repoTab, setRepoTab] = useState<'overview' | 'wiki'>('overview');
  const [kbModalOpen, setKbModalOpen] = useState(false);
  const [wsImporting, setWsImporting] = useState(false);

  const recommendedSkillForTask = (taskType: string): string => {
    switch (taskType) {
      case 'CSV_ANALYSIS':
        return 'csv-data-analyst';
      case 'REPO_CHECK':
        return 'repo-wiki-guide';
      case 'WEB_ACCEPTANCE':
        return 'task-evidence-investigator';
      case 'WEB_DIGEST':
      case 'WEB_COMPARE':
        return 'web-deep-research';
      default:
        return '';
    }
  };

  const handleOpenInWorkspace = async () => {
    if (!task || wsImporting) return;
    setWsImporting(true);
    try {
      const res = await workspaceApi.importFromTask('default', task.id, true);
      const skill = recommendedSkillForTask(task.task_type);
      const skillQs = skill ? `&skill=${encodeURIComponent(skill)}` : '';
      window.location.assign(
        `/ui/agent.html?workspace=${encodeURIComponent(res.workspace_id)}&resource=${encodeURIComponent(res.id)}${skillQs}`,
      );
    } catch (err) {
      window.alert(err instanceof Error ? err.message : '导入云端工作空间失败');
    } finally {
      setWsImporting(false);
    }
  };

  const { kbDocs, isIngested, refreshKbStatus } = useTaskKbStatus(task?.id ?? null);

  useEffect(() => {
    setGenericTab('steps');
    setRepoTab('overview');
  }, [task?.id]);

  if (loading && !task) {
    return (
      <div className="tp-detail-panel" data-testid="task-detail-panel">
        <header className="tp-detail-header">
          <div>
            <h2 className="tp-detail-title">正在加载任务详情…</h2>
          </div>
          <button type="button" className="tp-icon-btn" aria-label="关闭详情" onClick={onClose}>
            ×
          </button>
        </header>
      </div>
    );
  }

  if (error && !task) {
    return (
      <div className="tp-detail-panel" data-testid="task-detail-panel">
        <header className="tp-detail-header">
          <div>
            <h2 className="tp-detail-title">加载失败</h2>
            <p className="tp-error-text">{error}</p>
          </div>
          <button type="button" className="tp-icon-btn" aria-label="关闭详情" onClick={onClose}>
            ×
          </button>
        </header>
      </div>
    );
  }

  if (!task) return null;

  const summary = getTaskSummary(task);
  const datasets = Array.isArray(summary.datasets) ? summary.datasets : [];
  const headingTitle =
    task.task_type === 'WEB_COMPARE'
      ? targetLabel(task)
      : task.task_type === 'CSV_ANALYSIS' && datasets.length > 1
        ? `${TASK_TYPE_LABELS[task.task_type]} · ${datasets.length} 个数据集`
        : `${TASK_TYPE_LABELS[task.task_type] || task.task_type} · ${targetLabel(task)}`;

  const renderSteps = () => <StepsList steps={task.steps} />;
  const renderArtifacts = (list: Artifact[] = task.artifacts) => (
    <ArtifactListGrid artifacts={list} onPreview={onPreviewArtifact} />
  );

  const knowledge =
    summary.knowledge && typeof summary.knowledge === 'object'
      ? (summary.knowledge as Record<string, unknown>)
      : null;
  const repoVisibleArtifacts = task.artifacts.filter((a) => a.filename !== 'repo-knowledge.json');
  const repoWikiMd = task.artifacts.find((a) => a.filename === 'repo-wiki.md');
  const screenshots = task.artifacts.filter((a) => a.content_type?.startsWith('image/'));
  const reportMd =
    task.artifacts.find((a) => a.filename === 'research-report.md') ||
    task.artifacts.find((a) => a.filename === 'compare.md') ||
    task.artifacts.find((a) => a.filename === 'digest.md') ||
    task.artifacts.find((a) => a.filename.endsWith('.md'));
  const compareUrls = Array.isArray(task.params?.urls) ? (task.params.urls as string[]) : [];

  return (
    <div className="tp-detail-panel" data-testid="task-detail-panel">
      <header className="tp-detail-header">
        <div style={{ minWidth: 0 }}>
          <p className="tp-detail-eyebrow">{TASK_TYPE_LABELS[task.task_type] || task.task_type}</p>
          <h2 className="tp-detail-title">{headingTitle}</h2>
          <p className="tp-detail-id">任务 {shortId(task.id)}</p>
        </div>
        <div className="tp-detail-header-right">
          <span className="tp-status-badge" data-status={task.status}>
            {executionStatusLabel(task)}
          </span>
          <button type="button" className="tp-icon-btn" aria-label="关闭详情" onClick={onClose}>
            ×
          </button>
        </div>
      </header>

      <div className="tp-detail-meta">
        <span>创建：{formatTime(task.created_at)}</span>
        <span>开始：{formatTime(task.started_at)}</span>
        <span>结束：{formatTime(task.finished_at)}</span>
        <span>步骤：{task.steps.length}</span>
        <span>尝试次数：{task.attempt ?? 1}</span>
        {task.retry_of && <span>重试自：{shortId(task.retry_of)}</span>}
        {batchName(task) && <span>批次：{batchName(task)}</span>}
        {task.tags.length > 0 && (
          <span className="tp-task-tags">
            {task.tags.map((tag) => (
              <span key={tag} className="tp-tag-chip" data-color={tagColor(tag)}>
                {tag}
              </span>
            ))}
          </span>
        )}
      </div>

      <div className="tp-detail-actions">
        {(task.status === 'PENDING' || task.status === 'RUNNING') && (
          <button type="button" className="tp-btn small danger" onClick={() => onCancel(task)}>
            取消任务
          </button>
        )}
        {RETRYABLE_STATUSES.has(task.status) && (
          <button type="button" className="tp-btn small" onClick={() => onRetry(task)}>
            重试任务
          </button>
        )}
        {Boolean(task.params?._batch_id) && (
          <button type="button" className="tp-btn small" onClick={() => onRerunBatch(task)}>
            重跑本批
          </button>
        )}
        <button
          type="button"
          className="tp-btn small"
          disabled={wsImporting}
          title="将任务原件与产物以只读快照导入云端 Agent 工作空间进行深入分析"
          onClick={handleOpenInWorkspace}
        >
          {wsImporting ? '导入中…' : '转入云端工作空间'}
        </button>
        <button
          type="button"
          className="tp-btn small"
          title={
            isIngested
              ? `已存入：${kbDocs.map((d) => d.kb_name).join('、')}（点击可再次添加或存入其他知识库）`
              : '把任务报告、对话记录和产物存入知识库'
          }
          onClick={() => setKbModalOpen(true)}
        >
          {isIngested ? '已入库 · 再次添加' : '添加到知识库'}
        </button>
        {task.artifacts.length > 0 && (
          <a className="tp-btn small" href={tasksApi.taskArchiveUrl(task.id)} download>
            下载产物包
          </a>
        )}
      </div>

      <div className="tp-detail-body">
        <PrimaryReport task={task} onPreview={onPreviewArtifact} />
        {task.task_type === 'WEB_ACCEPTANCE' ? (
          <WebInspectionView
            task={task}
            onPreviewArtifact={onPreviewArtifact}
            onRerunWithConfig={onRerunInspection}
            renderSteps={renderSteps}
            renderArtifactList={(list) => renderArtifacts(list)}
          />
        ) : task.task_type === 'CSV_ANALYSIS' ? (
          <CsvEchartsView
            task={task}
            onPreviewArtifact={onPreviewArtifact}
            renderSteps={renderSteps}
            renderArtifacts={() => renderArtifacts()}
          />
        ) : task.task_type === 'REPO_CHECK' ? (
          <div className="tp-workspace-grid">
            <div className="tp-workspace-main">
              <ResultSummaryCard task={task} />

              {repoWikiMd && (
                <div className="tp-detail-tabs" style={{ marginBottom: 12 }}>
                  <button
                    type="button"
                    className={`tp-detail-tab ${repoTab === 'overview' ? 'is-active' : ''}`}
                    onClick={() => setRepoTab('overview')}
                  >
                    体检总览
                  </button>
                  <button
                    type="button"
                    className={`tp-detail-tab ${repoTab === 'wiki' ? 'is-active' : ''}`}
                    onClick={() => setRepoTab('wiki')}
                  >
                    架构导读 (DeepWiki)
                  </button>
                </div>
              )}

              {repoTab === 'wiki' && repoWikiMd ? (
                <section className="tp-card">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 8 }}>
                    <h3 style={{ margin: 0 }}>代码仓库架构导读（DeepWiki）</h3>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      {summary.wiki_total_files !== undefined && (
                        <span className="tp-tag-chip">扫描 {String(summary.wiki_total_files)} 文件</span>
                      )}
                      {summary.wiki_trace_steps !== undefined && (
                        <span className="tp-tag-chip">追踪 {String(summary.wiki_trace_steps)} 步</span>
                      )}
                      <span className="tp-tag-chip">
                        {summary.wiki_citation_passed === false ? '引用含待核查项' : '路径引用校验通过'}
                      </span>
                    </div>
                  </div>
                  <MarkdownReportPreview artifact={repoWikiMd} />
                </section>
              ) : (
                <>
                  {knowledge && (
                    <section className="tp-card">
                      <h3>仓库资料</h3>
                      <dl className="tp-kv-grid">
                        <div className="tp-kv-item">
                          <dt>项目名称</dt>
                          <dd>{String(knowledge.name || '未识别')}</dd>
                        </div>
                        <div className="tp-kv-item">
                          <dt>项目类型</dt>
                          <dd>{String(knowledge.toolchain || '未识别')}</dd>
                        </div>
                        <div className="tp-kv-item">
                          <dt>测试命令</dt>
                          <dd>{String(knowledge.test_command || '未执行')}</dd>
                        </div>
                        <div className="tp-kv-item">
                          <dt>Python 要求</dt>
                          <dd>{String(knowledge.requires_python || '未声明')}</dd>
                        </div>
                      </dl>
                      {Boolean(knowledge.description) && (
                        <p className="tp-conclusion">{String(knowledge.description)}</p>
                      )}
                      {Array.isArray(knowledge.dependencies) && knowledge.dependencies.length > 0 && (
                        <div style={{ marginTop: 10, display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                          <span className="tp-filter-label">声明依赖：</span>
                          {(knowledge.dependencies as string[]).slice(0, 12).map((dep) => (
                            <code key={dep} className="tp-tag-chip">
                              {dep}
                            </code>
                          ))}
                        </div>
                      )}
                    </section>
                  )}

                  <details className="tp-card" >
                    <summary style={{ cursor: 'pointer', fontWeight: 600 }}>
                      任务产物（{repoVisibleArtifacts.length}）
                    </summary>
                    <div style={{ marginTop: 10 }}>{renderArtifacts(repoVisibleArtifacts)}</div>
                  </details>

                  <details className="tp-card">
                    <summary style={{ cursor: 'pointer', fontWeight: 600 }}>
                      执行步骤（{task.steps.length}）
                    </summary>
                    <div style={{ marginTop: 10 }}>{renderSteps()}</div>
                  </details>
                </>
              )}
            </div>
            <aside className="tp-workspace-side">
              <TaskChatPanel
                task={task}
                title="就这个仓库继续提问"
                placeholder="例如：这个项目能解决什么问题？怎么运行测试？"
              />
            </aside>
          </div>
        ) : task.task_type === 'WEB_DIGEST' || task.task_type === 'WEB_COMPARE' ? (
          <div className="tp-workspace-grid">
            <div className="tp-workspace-main">
              <ResultSummaryCard task={task} />

              {task.task_type === 'WEB_COMPARE' && compareUrls.length > 0 && (
                <section className="tp-card">
                  <h3>对比来源</h3>
                  <ol style={{ margin: '6px 0 0', paddingLeft: 20, fontSize: 13 }}>
                    {compareUrls.map((url) => (
                      <li key={url} style={{ marginBottom: 4, wordBreak: 'break-all' }}>
                        <a href={url} target="_blank" rel="noreferrer" style={{ color: 'var(--primary)' }}>
                          {url}
                        </a>
                      </li>
                    ))}
                  </ol>
                </section>
              )}

              <MarkdownReportPreview artifact={reportMd} />

              {screenshots.length > 0 && (
                <details className="tp-card">
                  <summary style={{ cursor: 'pointer', fontWeight: 600 }}>
                    页面截图（{screenshots.length}）
                  </summary>
                  <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 10 }}>
                    {screenshots.map((shot) => (
                      <div key={shot.id}>
                        <span className="tp-field-hint">{shot.filename}</span>
                        <img
                          className="tp-inspection-screenshot"
                          src={tasksApi.artifactDownloadUrl(shot.id, true)}
                          alt={shot.filename}
                          onClick={() => onPreviewArtifact(shot)}
                        />
                      </div>
                    ))}
                  </div>
                </details>
              )}

              <details className="tp-card" >
                <summary style={{ cursor: 'pointer', fontWeight: 600 }}>
                  任务产物（{task.artifacts.length}）
                </summary>
                <div style={{ marginTop: 10 }}>{renderArtifacts()}</div>
              </details>

              <details className="tp-card">
                <summary style={{ cursor: 'pointer', fontWeight: 600 }}>
                  执行步骤（{task.steps.length}）
                </summary>
                <div style={{ marginTop: 10 }}>{renderSteps()}</div>
              </details>
            </div>

            <aside className="tp-workspace-side">
              <TaskChatPanel
                task={task}
                title={task.task_type === 'WEB_COMPARE' ? '就这份对比继续提问' : '就这个网页继续提问'}
                placeholder={
                  task.task_type === 'WEB_COMPARE'
                    ? '例如：这两页在价格上有什么差异？'
                    : '例如：这篇内容主要讲了什么？'
                }
              />
            </aside>
          </div>
        ) : (
          <>
            <ResultSummaryCard task={task} />
            <div className="tp-detail-tabs">
              <button
                type="button"
                className={`tp-detail-tab ${genericTab === 'steps' ? 'is-active' : ''}`}
                onClick={() => setGenericTab('steps')}
              >
                执行步骤 {task.steps.length}
              </button>
              <button
                type="button"
                className={`tp-detail-tab ${genericTab === 'artifacts' ? 'is-active' : ''}`}
                onClick={() => setGenericTab('artifacts')}
              >
                任务产物 {task.artifacts.length}
              </button>
            </div>
            {genericTab === 'steps' ? renderSteps() : renderArtifacts()}
          </>
        )}
      </div>

      <KbIngestModal
        open={kbModalOpen}
        taskId={task.id}
        onClose={() => setKbModalOpen(false)}
        onIngested={refreshKbStatus}
      />
    </div>
  );
};
