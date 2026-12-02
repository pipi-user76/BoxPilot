import React, { useEffect, useState } from 'react';
import { MarkdownContent } from '../../components/MarkdownContent';
import { tasksApi } from '../../api';
import type { Artifact, ArtifactPreviewResponse } from '../../types';
import { formatSize } from './constants';

export interface ArtifactPreviewModalProps {
  artifact: Artifact | null;
  onClose: () => void;
}

export const ArtifactPreviewModal: React.FC<ArtifactPreviewModalProps> = ({ artifact, onClose }) => {
  const [loading, setLoading] = useState(false);
  const [preview, setPreview] = useState<ArtifactPreviewResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!artifact) {
      setPreview(null);
      setError(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    setPreview(null);

    tasksApi
      .previewArtifact(artifact.id)
      .then((data) => {
        if (!cancelled) setPreview(data);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : '预览加载失败');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [artifact]);

  useEffect(() => {
    if (!artifact) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [artifact, onClose]);

  if (!artifact) return null;

  const downloadUrl = tasksApi.artifactDownloadUrl(artifact.id);

  return (
    <div
      className="tp-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={`预览 ${artifact.filename}`}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="tp-modal is-wide">
        <header className="tp-modal-head">
          <div>
            <h3>{artifact.filename}</h3>
            {preview && (
              <span className="tp-field-hint">
                {formatSize(preview.size_bytes)}
                {preview.truncated ? ' · 内容已截断' : ''}
              </span>
            )}
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <a className="tp-btn small" href={preview?.sha256 ? `${downloadUrl}?expected_sha256=${encodeURIComponent(preview.sha256)}` : downloadUrl} download={artifact.filename}>
              下载
            </a>
            <button type="button" className="tp-icon-btn" aria-label="关闭预览" onClick={onClose}>
              ×
            </button>
          </div>
        </header>
        <div className="tp-modal-body">
          {loading && <p className="tp-note">正在加载预览…</p>}
          {error && <p className="tp-error-text">{error}</p>}
          {!loading && !error && preview && (
            <>
              {preview.kind === 'text' ? (
                preview.filename.endsWith('.md') ? <MarkdownContent content={preview.text || ''} /> : <pre className="tp-preview-text">{preview.text || ''}</pre>
              ) : preview.kind === 'image' ? (
                <img className="tp-preview-image" src={preview.sha256 ? `${downloadUrl}?inline=1&expected_sha256=${encodeURIComponent(preview.sha256)}` : `${downloadUrl}?inline=1`} alt={preview.filename} />
              ) : (
                <p className="tp-note">该文件类型不支持在线预览，请下载后查看。</p>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};
