import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiError, schedulesApi } from '../../api';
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
  const [runs, setRuns] = useState<TaskRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError('');
    schedulesApi
      .listRuns(schedule.id, 20)
      .then((data) => {
        if (!cancelled) {
          setRuns(Array.isArray(data) ? data : []);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError || err instanceof Error ? err.message : '加载执行历史失败');
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [schedule.id]);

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

        {loading ? (
          <p className="bp-modal-note">正在加载执行记录…</p>
        ) : error ? (
          <p className="bp-modal-error" role="alert">
            {error}
          </p>
        ) : runs.length === 0 ? (
          <p className="bp-modal-note">还没有执行记录。</p>
        ) : (
          <div className="bp-history-list" data-testid="schedule-history-list">
            {runs.map((task) => {
              const display = getRunStatusDisplay(task);
              return (
                <Link
                  key={task.id}
                  to={`/task_list.html?task=${encodeURIComponent(task.id)}`}
                  className="bp-history-row"
                  onClick={onClose}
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
                  <span>{(task.steps || []).length} 个步骤</span>
                </Link>
              );
            })}
          </div>
        )}

        <div className="bp-modal-foot">
          <button type="button" className="bp-btn" onClick={onClose}>
            关闭
          </button>
        </div>
      </div>
    </div>
  );
};
