import { useEffect, useState } from 'react';
import { tasksApi } from '../../api';
import { MarkdownContent } from '../../components/MarkdownContent';
import type { Artifact, ArtifactPreviewResponse, TaskRecord } from '../../types';

const NAMES: Record<string, string[]> = { WEB_DIGEST: ['research-report.md', 'digest.md'], WEB_COMPARE: ['compare.md'], CSV_ANALYSIS: ['report.md'], REPO_CHECK: ['check-report.md'], WEB_ACCEPTANCE: ['inspection-report.md'] };

export function PrimaryReport({ task, onPreview }: { task: TaskRecord; onPreview: (artifact: Artifact) => void }) {
  const artifact = (NAMES[task.task_type] || []).map(name => task.artifacts.find(a => a.filename === name)).find(Boolean);
  const [preview, setPreview] = useState<ArtifactPreviewResponse | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    setPreview(null); setError('');
    if (artifact) void tasksApi.previewArtifact(artifact.id).then(data => { if (active) setPreview(data); }).catch(() => { if (active) setError('报告暂不可读取，可打开详情重试。'); });
    return () => { active = false; };
  }, [artifact?.id]);
  if (!artifact) return null;
  return <section className="tp-card" aria-label="主报告"><div style={{ display: 'flex', justifyContent: 'space-between', gap: 12 }}><h2>{artifact.title || '主要成果'}</h2><button type="button" className="tp-btn small" onClick={() => onPreview(artifact)}>全屏阅读与下载</button></div>{preview ? <><MarkdownContent content={preview.text || ''} />{preview.truncated && <p>当前为截断预览，请下载同版本完整报告。</p>}</> : <p>{error || '正在加载主报告…'}</p>}</section>;
}
