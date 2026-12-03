import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ApiError, schedulesApi, workspaceApi } from '../../api';
import { notifySessionsChanged } from '../../components/ConversationHistory';
import type { ScheduleRecord, TaskRecord } from '../../types';
import { getRunStatusDisplay } from './verdict';

export interface ScheduleHistoryModalProps {
  schedule: ScheduleRecord;
  onClose: () => void;
}

function formatTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getMonth() + 1}/${date.getDate()} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export const ScheduleHistoryModal: React.FC<ScheduleHistoryModalProps> = ({ schedule, onClose }) => {
  const navigate = useNavigate();
  const [runs, setRuns] = useState<TaskRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [openingTaskId, setOpeningTaskId] = useState<string | null>(null);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  const loadRuns = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await schedulesApi.listRuns(schedule.id, 20);
      setRuns(Array.isArray(data) ? data : []);
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : '加载执行历史失败');
    } finally {
      setLoading(false);
    }
  }, [schedule.id]);

  useEffect(() => {
    void loadRuns();
  }, [loadRuns]);

  const handleOpenInWorkspace = async (task: TaskRecord) => {
    if (openingTaskId) return;
    setOpeningTaskId(task.id);
    setError('');
    try {
      const res = await workspaceApi.openFromTask(task.id);
      if (res.created) {
        notifySessionsChanged();
      }
      onClose();
      navigate(`/agent?workspace=${encodeURIComponent(res.workspace_id)}`);
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : '打开工作台失败');
    } finally {
      setOpeningTaskId(null);
    }
  };

  return (
    <div
      className="bp-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="history-modal-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="bp-modal">
        <div className="bp-modal-head">
          <h3 id="history-modal-title">执行历史 · {schedule.name}</h3>
          <button type="button" className="bp-modal-close" aria-label="关闭" onClick={onClose}>
            ×
          </button>
        </div>

        {loading && runs.length === 0 ? (
          <p className="bp-modal-note">正在加载执行记录…</p>
        ) : error && runs.length === 0 ? (
          <p className="bp-modal-error" role="alert">
            {error}
          </p>
        ) : runs.length === 0 ? (
          <p className="bp-modal-note">还没有执行记录。</p>
        ) : (
          <>
            {error && (
              <p className="bp-modal-error" role="alert">
                {error}
              </p>
            )}
            <div className="bp-history-list" data-testid="schedule-history-list">
              {runs.map((task) => {
                const display = getRunStatusDisplay(task);
                const opening = openingTaskId === task.id;
                return (
                  <button
                    key={task.id}
                    type="button"
                    className="bp-history-row"
                    disabled={Boolean(openingTaskId)}
                    onClick={() => void handleOpenInWorkspace(task)}
                  >
                    <span>{formatTime(task.created_at)}</span>
                    <span className="bp-status-stack">
                      <span className={`bp-status-badge ${display.execTone}`}>
                        <i />
                        {display.execLabel}
                      </span>
                      {display.verdict && display.verdictTone && display.verdictLabel && (
                        <span
                          className={`bp-status-badge ${display.verdictTone}`}
                          data-verdict={display.verdict}
                        >
                          <i />
                          {display.verdictLabel}
                        </span>
                      )}
                    </span>
                    <span className="bp-history-meta">
                      {opening ? '正在打开…' : `${(task.steps || []).length} 个步骤 · 在工作台查看`}
                    </span>
                  </button>
                );
              })}
            </div>
          </>
        )}

        <div className="bp-modal-foot">
          <button type="button" className="bp-btn" onClick={() => void loadRuns()} disabled={loading}>
            {loading ? '刷新中…' : '刷新'}
          </button>
          <button type="button" className="bp-btn" onClick={onClose}>
            关闭
          </button>
        </div>
      </div>
    </div>
  );
};
