import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { ApiError, schedulesApi } from '../api';
import { notifySessionsChanged } from '../components/ConversationHistory';
import type { ScheduleRecord, TaskRecord, TaskType } from '../types';
import { formatCronRule } from '../features/schedules/cron';
import { ScheduleHistoryModal } from '../features/schedules/ScheduleHistoryModal';
import { ScheduleModal } from '../features/schedules/ScheduleModal';
import { getRunStatusDisplay } from '../features/schedules/verdict';
import '../features/users/users.css';
import '../features/schedules/schedules.css';

const TYPE_LABELS: Record<TaskType, string> = {
  WEB_DIGEST: '网页资料整理',
  WEB_COMPARE: '多网页对比',
  CSV_ANALYSIS: 'CSV 数据分析',
  REPO_CHECK: '代码仓库体检',
  WEB_ACCEPTANCE: '网页检查与验收',
  MOCK: '开发验证',
};

const TYPE_SHORT: Record<TaskType, string> = {
  WEB_DIGEST: '网页整理',
  WEB_COMPARE: '网页对比',
  CSV_ANALYSIS: 'CSV 分析',
  REPO_CHECK: '仓库体检',
  WEB_ACCEPTANCE: '网页验收',
  MOCK: '开发验证',
};

function formatTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getMonth() + 1}/${date.getDate()} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function renderStatus(record: ScheduleRecord, lastRun: TaskRecord | null | undefined) {
  if (!record.enabled) {
    return (
      <span className="bp-status-badge neutral">
        <i />
        已暂停
      </span>
    );
  }
  if (!lastRun) {
    return (
      <span className="bp-status-badge neutral">
        <i />
        未执行
      </span>
    );
  }
  const display = getRunStatusDisplay(lastRun);
  return (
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
  );
}

export const SchedulesPage: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const [items, setItems] = useState<ScheduleRecord[]>([]);
  const [lastRuns, setLastRuns] = useState<Record<string, TaskRecord | null>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [search, setSearch] = useState('');

  // Modals
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<ScheduleRecord | null>(null);
  const [historyTarget, setHistoryTarget] = useState<ScheduleRecord | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ScheduleRecord | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const list = await schedulesApi.list();
      const schedules = Array.isArray(list) ? list : [];
      setItems(schedules);

      const entries = await Promise.all(
        schedules.map(async (item) => {
          try {
            const runs = await schedulesApi.listRuns(item.id, 1);
            return [item.id, Array.isArray(runs) && runs[0] ? runs[0] : null] as const;
          } catch {
            return [item.id, null] as const;
          }
        }),
      );
      setLastRuns(Object.fromEntries(entries));
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : '加载定时任务失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (location.hash === '#new') {
      setEditing(null);
      setModalOpen(true);
    }
  }, [location.hash]);

  useEffect(() => {
    if (!deleteTarget) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setDeleteTarget(null);
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [deleteTarget]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return items;
    return items.filter((item) => {
      const label = (TYPE_LABELS[item.task_type] || item.task_type).toLowerCase();
      return (
        item.name.toLowerCase().includes(q) ||
        label.includes(q) ||
        item.cron.toLowerCase().includes(q)
      );
    });
  }, [items, search]);

  const handleToggle = async (record: ScheduleRecord) => {
    setBusyId(record.id);
    setError('');
    try {
      await schedulesApi.update(record.id, { enabled: !record.enabled });
      await load();
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : '状态切换失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleRunNow = async (record: ScheduleRecord) => {
    setBusyId(record.id);
    setError('');
    setNotice('');
    try {
      const task = await schedulesApi.runNow(record.id);
      setNotice(`已触发「${record.name}」立即执行（#${task.id.slice(0, 8)}），可在执行历史中查看进度与结果。`);
      await load();
      setHistoryTarget(record);
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : '立即执行失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleOpenWorkspace = async (record: ScheduleRecord) => {
    setBusyId(record.id);
    setError('');
    try {
      const res = await schedulesApi.openWorkspace(record.id);
      notifySessionsChanged();
      navigate(`/agent?workspace=${encodeURIComponent(res.workspace_id)}`);
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : '打开定时会话失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return;
    setBusyId(deleteTarget.id);
    setError('');
    try {
      await schedulesApi.delete(deleteTarget.id);
      setDeleteTarget(null);
      await load();
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : '删除失败');
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="bp-schedules-page">
      <div className="bp-schedules-container">
        <div className="bp-schedules-header">
          <div>
            <h2>定时任务</h2>
          </div>
          <div className="bp-users-actions">
            <button type="button" className="bp-btn" onClick={() => void load()} disabled={loading}>
              {loading ? '刷新中…' : '刷新'}
            </button>
            <button
              type="button"
              className="bp-btn primary"
              onClick={() => {
                setEditing(null);
                setModalOpen(true);
              }}
            >
              新建定时任务
            </button>
          </div>
        </div>

        {error && (
          <div className="bp-users-banner is-error" role="alert">
            <span>{error}</span>
          </div>
        )}

        {notice && (
          <div className="bp-users-banner is-success" role="status">
            <span>{notice}</span>
            <button
              type="button"
              className="bp-btn small"
              aria-label="关闭提示"
              onClick={() => setNotice('')}
            >
              关闭
            </button>
          </div>
        )}

        <div className="bp-schedules-panel">
          <div className="bp-schedules-toolbar">
            <input
              type="search"
              className="bp-schedules-search"
              placeholder="搜索任务名称、类型或 Cron…"
              aria-label="搜索定时任务"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <span className="bp-users-count">共 {filtered.length} 个定时任务</span>
          </div>

          <div className="bp-schedule-head">
            <span>名称</span>
            <span>类型</span>
            <span className="bp-schedule-col-rule">周期</span>
            <span>下次执行</span>
            <span className="bp-schedule-col-last">上次执行</span>
            <span>状态</span>
            <span>操作</span>
          </div>

          {loading && items.length === 0 ? (
            <div className="bp-schedules-empty">正在加载定时任务…</div>
          ) : filtered.length === 0 ? (
            <div className="bp-schedules-empty">暂无定时任务，点击右上角「新建定时任务」开始创建。</div>
          ) : (
            filtered.map((record) => {
              const isBusy = busyId === record.id;
              return (
                <div
                  key={record.id}
                  className="bp-schedule-row"
                  data-testid={`schedule-row-${record.id}`}
                >
                  <button
                    type="button"
                    className="bp-schedule-name"
                    onClick={() => setHistoryTarget(record)}
                    title="查看执行历史"
                  >
                    <strong>{record.name}</strong>
                    <small>#{record.id.slice(0, 8)}</small>
                  </button>
                  <span className="bp-schedule-cell">
                    {TYPE_SHORT[record.task_type] || record.task_type}
                  </span>
                  <span className="bp-schedule-rule bp-schedule-col-rule">
                    <span>{formatCronRule(record.cron)}</span>
                    <code>{record.cron}</code>
                  </span>
                  <span className="bp-schedule-cell">
                    {record.enabled ? formatTime(record.next_run_at) : '已暂停'}
                  </span>
                  <span className="bp-schedule-cell bp-schedule-col-last">
                    {formatTime(record.last_run_at)}
                  </span>
                  <span>{renderStatus(record, lastRuns[record.id])}</span>
                  <span className="bp-schedule-actions">
                    <button
                      type="button"
                      className="bp-link-btn"
                      disabled={isBusy}
                      onClick={() => void handleToggle(record)}
                    >
                      {record.enabled ? '暂停' : '启用'}
                    </button>
                    <button
                      type="button"
                      className="bp-link-btn"
                      disabled={isBusy}
                      onClick={() => void handleRunNow(record)}
                    >
                      立即执行
                    </button>
                    <button
                      type="button"
                      className="bp-link-btn"
                      disabled={isBusy}
                      onClick={() => void handleOpenWorkspace(record)}
                    >
                      进入会话
                    </button>
                    <button
                      type="button"
                      className="bp-link-btn"
                      onClick={() => setHistoryTarget(record)}
                    >
                      历史
                    </button>
                    <button
                      type="button"
                      className="bp-link-btn"
                      onClick={() => {
                        setEditing(record);
                        setModalOpen(true);
                      }}
                    >
                      编辑
                    </button>
                    <button
                      type="button"
                      className="bp-link-btn danger"
                      disabled={isBusy}
                      onClick={() => setDeleteTarget(record)}
                    >
                      删除
                    </button>
                  </span>
                </div>
              );
            })
          )}
        </div>
      </div>

      {modalOpen && (
        <ScheduleModal
          record={editing}
          onClose={() => setModalOpen(false)}
          onSaved={() => {
            setModalOpen(false);
            notifySessionsChanged();
            void load();
          }}
        />
      )}

      {historyTarget && (
        <ScheduleHistoryModal
          schedule={historyTarget}
          onClose={() => setHistoryTarget(null)}
        />
      )}

      {deleteTarget && (
        <div
          className="bp-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-schedule-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) setDeleteTarget(null);
          }}
        >
          <div className="bp-modal">
            <div className="bp-modal-head">
              <h3 id="delete-schedule-title">删除定时任务</h3>
              <button
                type="button"
                className="bp-modal-close"
                aria-label="关闭"
                onClick={() => setDeleteTarget(null)}
              >
                ×
              </button>
            </div>
            <p className="bp-modal-note">
              确定要删除定时任务「{deleteTarget.name}」吗？已创建的历史执行任务会保留。
            </p>
            <div className="bp-modal-foot">
              <button type="button" className="bp-btn" onClick={() => setDeleteTarget(null)}>
                取消
              </button>
              <button
                type="button"
                className="bp-btn danger-solid"
                disabled={busyId === deleteTarget.id}
                onClick={() => void handleConfirmDelete()}
              >
                确认删除
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
