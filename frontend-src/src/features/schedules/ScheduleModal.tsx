import React, { useEffect, useRef, useState } from 'react';
import { ApiError, schedulesApi, tasksApi } from '../../api';
import { useAuth, type AuthContextValue } from '../../contexts/AuthContext';
import type { ScheduleCreate, ScheduleRecord, TaskRecord, TaskType } from '../../types';
import {
  buildCronFromBuilder,
  formatCronRule,
  parseCronToBuilder,
  validateCron,
  type CronBuilderState,
  type CronMode,
} from './cron';

export interface ScheduleModalProps {
  record: ScheduleRecord | null;
  onClose: () => void;
  onSaved: () => void;
}

const BUSINESS_TYPES: Array<{ value: TaskType; label: string }> = [
  { value: 'WEB_DIGEST', label: '网页资料整理' },
  { value: 'WEB_COMPARE', label: '多网页对比' },
  { value: 'CSV_ANALYSIS', label: 'CSV 数据分析' },
  { value: 'REPO_CHECK', label: '代码仓库体检' },
  { value: 'WEB_ACCEPTANCE', label: '网页检查与验收' },
];

function useOptionalAuth(): AuthContextValue | null {
  try {
    return useAuth();
  } catch {
    return null;
  }
}

function extractUrlsText(params: Record<string, unknown>): string {
  if (Array.isArray(params.urls)) {
    return params.urls.map((u) => String(u)).join('\n');
  }
  return '';
}

function extractDimensionsText(params: Record<string, unknown>): string {
  if (Array.isArray(params.dimensions)) {
    return params.dimensions
      .map((d) => String(d).trim())
      .filter(Boolean)
      .join('、');
  }
  if (typeof params.dimensions === 'string') {
    return params.dimensions;
  }
  return '';
}

function parseDimensions(raw: string): string[] {
  const parts = raw
    .split(/[,，、;；\r\n]+/)
    .map((item) => item.trim())
    .filter(Boolean);
  return Array.from(new Set(parts));
}

export const ScheduleModal: React.FC<ScheduleModalProps> = ({ record, onClose, onSaved }) => {
  const auth = useOptionalAuth();
  const currentUserId = auth?.user?.id ?? null;

  const isEditing = Boolean(record);
  const existingChecks =
    record?.task_type === 'WEB_ACCEPTANCE' && Array.isArray(record.params?.checks)
      ? record.params.checks.map((c) => String(c))
      : null;
  const isEditingV2Acceptance =
    record?.task_type === 'WEB_ACCEPTANCE' &&
    (existingChecks !== null || Boolean(record.params?.check_options));
  const titleCheckRequired =
    !isEditingV2Acceptance || (existingChecks !== null && existingChecks.includes('title'));

  const [name, setName] = useState(record?.name ?? '');
  const [taskType, setTaskType] = useState<TaskType>(record?.task_type ?? 'WEB_DIGEST');

  // Task params
  const [url, setUrl] = useState(String(record?.params?.url ?? ''));
  const [urlsText, setUrlsText] = useState(extractUrlsText(record?.params ?? {}));
  const [compareDimensions, setCompareDimensions] = useState(
    extractDimensionsText(record?.params ?? {}),
  );
  const [repoUrl, setRepoUrl] = useState(String(record?.params?.repo_url ?? ''));
  const [expectedTitle, setExpectedTitle] = useState(String(record?.params?.expected_title ?? ''));
  const [mockTag, setMockTag] = useState(String(record?.params?.tag ?? ''));
  const [csvSourceTaskId, setCsvSourceTaskId] = useState(
    String(record?.params?.csv_source_task_id ?? ''),
  );

  // CSV source tasks + snapshot upload
  const [csvTasks, setCsvTasks] = useState<TaskRecord[]>([]);
  const [csvLoading, setCsvLoading] = useState(false);
  const [csvUploading, setCsvUploading] = useState(false);
  const [csvError, setCsvError] = useState('');
  const csvFileInputRef = useRef<HTMLInputElement | null>(null);

  // Cron builder
  const [cronState, setCronState] = useState<CronBuilderState>(() =>
    parseCronToBuilder(record?.cron ?? '0 8 * * *'),
  );

  const [formError, setFormError] = useState('');
  const [saving, setSaving] = useState(false);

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
    if (taskType !== 'CSV_ANALYSIS') return;
    let cancelled = false;
    setCsvLoading(true);
    setCsvError('');
    tasksApi
      .list({ task_type: 'CSV_ANALYSIS', page_size: 100 })
      .then((res) => {
        if (!cancelled) {
          const allItems = Array.isArray(res.items) ? res.items : [];
          // 管理员能看到所有用户的 CSV 任务，但后端仅允许引用本人上传的 CSV 任务作为定时快照来源
          const ownedItems = currentUserId
            ? allItems.filter((task) => !task.owner_id || task.owner_id === currentUserId)
            : allItems;
          setCsvTasks(ownedItems);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setCsvError('来源 CSV 任务加载失败，可直接上传新 CSV 生成快照。');
        }
      })
      .finally(() => {
        if (!cancelled) setCsvLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [taskType, currentUserId]);

  const currentCron = buildCronFromBuilder(cronState);
  const cronValidationError = validateCron(currentCron);

  const handleCsvUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const files = event.target.files ? Array.from(event.target.files) : [];
    event.target.value = '';
    if (files.length === 0) return;
    setCsvUploading(true);
    setCsvError('');
    try {
      const createdTask = await tasksApi.createCsv(files);
      setCsvTasks((prev) => [createdTask, ...prev.filter((t) => t.id !== createdTask.id)]);
      setCsvSourceTaskId(createdTask.id);
    } catch (err) {
      setCsvError(err instanceof ApiError || err instanceof Error ? err.message : 'CSV 上传失败');
    } finally {
      setCsvUploading(false);
    }
  };

  const buildParams = (): { params: Record<string, unknown>; error?: string } => {
    switch (taskType) {
      case 'WEB_DIGEST': {
        const trimmed = url.trim();
        if (!trimmed) return { params: {}, error: '请填写网页地址' };
        return { params: { url: trimmed } };
      }
      case 'WEB_COMPARE': {
        const urls = urlsText
          .split(/\r?\n/)
          .map((line) => line.trim())
          .filter(Boolean);
        if (urls.length < 2) {
          return { params: {}, error: '多网页对比至少需要填写 2 个网页地址（每行一个）' };
        }
        const dimensions = parseDimensions(compareDimensions);
        const params: Record<string, unknown> = { urls };
        if (dimensions.length > 0) {
          params.dimensions = dimensions;
        }
        return { params };
      }
      case 'CSV_ANALYSIS': {
        if (!csvSourceTaskId) {
          return { params: {}, error: '请选择已有 CSV 来源任务或上传新 CSV 文件' };
        }
        return { params: { csv_source_task_id: csvSourceTaskId } };
      }
      case 'REPO_CHECK': {
        const trimmed = repoUrl.trim();
        if (!trimmed) return { params: {}, error: '请填写代码仓库地址' };
        return { params: { repo_url: trimmed } };
      }
      case 'WEB_ACCEPTANCE': {
        const trimmedUrl = url.trim();
        const trimmedTitle = expectedTitle.trim();
        if (!trimmedUrl) {
          return { params: {}, error: '请填写网页地址' };
        }
        if (titleCheckRequired && !trimmedTitle) {
          return { params: {}, error: '请填写网页地址和预期标题' };
        }
        if (isEditingV2Acceptance && record) {
          const preserved: Record<string, unknown> = {
            ...record.params,
            url: trimmedUrl,
          };
          if (trimmedTitle) {
            preserved.expected_title = trimmedTitle;
          } else {
            delete preserved.expected_title;
          }
          return { params: preserved };
        }
        return { params: { url: trimmedUrl, expected_title: trimmedTitle } };
      }
      default: {
        const trimmed = mockTag.trim();
        return { params: trimmed ? { tag: trimmed } : {} };
      }
    }
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setFormError('');
    const trimmedName = name.trim();
    if (!trimmedName) {
      setFormError('请填写定时任务名称');
      return;
    }
    if (cronValidationError) {
      setFormError(cronValidationError);
      return;
    }
    const { params, error } = buildParams();
    if (error) {
      setFormError(error);
      return;
    }

    const payload: ScheduleCreate = {
      name: trimmedName,
      task_type: taskType,
      params,
      cron: currentCron,
    };

    setSaving(true);
    try {
      if (record) {
        await schedulesApi.edit(record.id, payload);
      } else {
        await schedulesApi.create(payload);
      }
      onSaved();
    } catch (err) {
      setFormError(err instanceof ApiError || err instanceof Error ? err.message : '保存失败，请稍后再试');
    } finally {
      setSaving(false);
    }
  };

  const hasExistingCsvId =
    Boolean(csvSourceTaskId) && !csvTasks.some((task) => task.id === csvSourceTaskId);

  return (
    <div
      className="bp-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="schedule-modal-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <form className="bp-modal" onSubmit={(e) => void handleSubmit(e)}>
        <div className="bp-modal-head">
          <h3 id="schedule-modal-title">{isEditing ? '编辑定时任务' : '新建定时任务'}</h3>
          <button type="button" className="bp-modal-close" aria-label="关闭" onClick={onClose}>
            ×
          </button>
        </div>

        <div className="bp-field">
          <label htmlFor="schedule-name">任务名称</label>
          <input
            id="schedule-name"
            type="text"
            autoFocus
            placeholder="例如：每日官网健康验收"
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
          />
        </div>

        <div className="bp-field">
          <label htmlFor="schedule-type">任务类型</label>
          <select
            id="schedule-type"
            value={taskType}
            disabled={isEditing}
            onChange={(e) => setTaskType(e.target.value as TaskType)}
          >
            {BUSINESS_TYPES.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
            {record?.task_type === 'MOCK' && <option value="MOCK">开发验证（历史任务）</option>}
          </select>
        </div>

        {taskType === 'WEB_DIGEST' && (
          <div className="bp-field">
            <label htmlFor="param-url">网页地址</label>
            <input
              id="param-url"
              type="url"
              placeholder="https://example.com"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          </div>
        )}

        {taskType === 'WEB_COMPARE' && (
          <>
            <div className="bp-field">
              <label htmlFor="param-urls">对比网页列表（每行一个 URL，至少 2 个）</label>
              <textarea
                id="param-urls"
                rows={3}
                placeholder={'https://example.com/a\nhttps://example.com/b'}
                value={urlsText}
                onChange={(e) => setUrlsText(e.target.value)}
              />
            </div>
            <div className="bp-field">
              <label htmlFor="param-dimensions">对比维度（可选，逗号或顿号分隔）</label>
              <input
                id="param-dimensions"
                type="text"
                placeholder="例如：价格方案、核心功能、部署方式"
                value={compareDimensions}
                onChange={(e) => setCompareDimensions(e.target.value)}
              />
            </div>
          </>
        )}

        {taskType === 'CSV_ANALYSIS' && (
          <div className="bp-field">
            <label htmlFor="param-csv-source">CSV 来源任务（输入快照）</label>
            <select
              id="param-csv-source"
              value={csvSourceTaskId}
              onChange={(e) => setCsvSourceTaskId(e.target.value)}
              disabled={csvLoading}
            >
              <option value="">
                {csvLoading ? '正在加载 CSV 来源任务…' : '请选择已上传 CSV 的任务'}
              </option>
              {csvTasks.map((task) => {
                const filename = String(task.params?.source_filename || 'CSV');
                return (
                  <option key={task.id} value={task.id}>
                    {filename} · {task.id.slice(0, 8)}
                  </option>
                );
              })}
              {hasExistingCsvId && (
                <option value={csvSourceTaskId}>已保存的输入快照 · {csvSourceTaskId.slice(0, 8)}</option>
              )}
            </select>

            <div className="bp-csv-upload-row">
              <input
                ref={csvFileInputRef}
                type="file"
                multiple
                accept=".csv,text/csv"
                aria-label="上传 CSV 快照文件"
                style={{ display: 'none' }}
                onChange={(e) => void handleCsvUpload(e)}
              />
              <button
                type="button"
                className="bp-btn small"
                disabled={csvUploading}
                onClick={() => csvFileInputRef.current?.click()}
              >
                {csvUploading ? '上传中…' : '上传新 CSV 生成快照'}
              </button>
              <span className="bp-modal-note" style={{ fontSize: '12px' }}>
                支持 1–5 个 CSV 文件；创建时保存独立快照，每次定时执行复用该快照。
              </span>
            </div>
            {csvError && (
              <p className="bp-modal-error" role="alert">
                {csvError}
              </p>
            )}
          </div>
        )}

        {taskType === 'REPO_CHECK' && (
          <div className="bp-field">
            <label htmlFor="param-repo">仓库地址</label>
            <input
              id="param-repo"
              type="url"
              placeholder="https://github.com/owner/repo"
              value={repoUrl}
              onChange={(e) => setRepoUrl(e.target.value)}
            />
          </div>
        )}

        {taskType === 'WEB_ACCEPTANCE' && (
          <>
            <div className="bp-field">
              <label htmlFor="param-url">网页地址</label>
              <input
                id="param-url"
                type="url"
                placeholder="https://example.com"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
              />
            </div>
            <div className="bp-field">
              <label htmlFor="param-title">
                {titleCheckRequired ? '预期标题' : '预期标题（可选，当前检查项未启用标题校验）'}
              </label>
              <input
                id="param-title"
                type="text"
                placeholder="页面标题"
                value={expectedTitle}
                onChange={(e) => setExpectedTitle(e.target.value)}
              />
            </div>
            {isEditingV2Acceptance && existingChecks && (
              <p className="bp-modal-note" data-testid="v2-acceptance-preserved-note">
                保存时将保留已配置的检查项（{existingChecks.join('、')}）与检查选项。
              </p>
            )}
          </>
        )}

        {taskType === 'MOCK' && (
          <div className="bp-field">
            <label htmlFor="param-tag">标记（可选）</label>
            <input
              id="param-tag"
              type="text"
              placeholder="用于区分不同任务"
              value={mockTag}
              onChange={(e) => setMockTag(e.target.value)}
            />
          </div>
        )}

        <div className="bp-field">
          <label htmlFor="cron-mode">执行频率（5 段 Cron）</label>
          <div className="bp-cron-builder">
            <select
              id="cron-mode"
              value={cronState.mode}
              onChange={(e) => {
                const nextMode = e.target.value as CronMode;
                setCronState((prev) => ({
                  ...prev,
                  mode: nextMode,
                  customCron: nextMode === 'custom' ? buildCronFromBuilder(prev) : prev.customCron,
                }));
              }}
            >
              <option value="minutes">每隔 N 分钟</option>
              <option value="hourly">每小时</option>
              <option value="daily">每天</option>
              <option value="weekly">每周</option>
              <option value="custom">自定义 Cron</option>
            </select>

            {cronState.mode === 'minutes' && (
              <input
                id="cron-every"
                type="number"
                min={1}
                max={59}
                aria-label="间隔分钟数"
                value={cronState.everyMinutes}
                onChange={(e) =>
                  setCronState((prev) => ({ ...prev, everyMinutes: Number(e.target.value) }))
                }
              />
            )}

            {cronState.mode === 'weekly' && (
              <select
                id="cron-weekday"
                aria-label="星期"
                value={cronState.weekday}
                onChange={(e) =>
                  setCronState((prev) => ({ ...prev, weekday: Number(e.target.value) }))
                }
              >
                <option value={1}>周一</option>
                <option value={2}>周二</option>
                <option value={3}>周三</option>
                <option value={4}>周四</option>
                <option value={5}>周五</option>
                <option value={6}>周六</option>
                <option value={0}>周日</option>
              </select>
            )}

            {(cronState.mode === 'daily' || cronState.mode === 'weekly') && (
              <input
                id="cron-hour"
                type="number"
                min={0}
                max={23}
                aria-label="小时"
                value={cronState.hour}
                onChange={(e) =>
                  setCronState((prev) => ({ ...prev, hour: Number(e.target.value) }))
                }
              />
            )}

            {(cronState.mode === 'hourly' ||
              cronState.mode === 'daily' ||
              cronState.mode === 'weekly') && (
              <input
                id="cron-minute"
                type="number"
                min={0}
                max={59}
                aria-label="分钟"
                value={cronState.minute}
                onChange={(e) =>
                  setCronState((prev) => ({ ...prev, minute: Number(e.target.value) }))
                }
              />
            )}
          </div>

          {cronState.mode === 'custom' && (
            <input
              id="cron-custom"
              type="text"
              aria-label="自定义 5 段 Cron 表达式"
              placeholder="分 时 日 月 周，例如：*/15 9-18 * * 1-5"
              value={cronState.customCron}
              onChange={(e) =>
                setCronState((prev) => ({ ...prev, customCron: e.target.value }))
              }
            />
          )}

          <div className="bp-cron-preview" data-testid="cron-preview">
            <span>
              cron：<code>{currentCron || '—'}</code>
            </span>
            <span>{cronValidationError ? '格式无效' : formatCronRule(currentCron)}</span>
          </div>
        </div>

        {formError && (
          <p className="bp-modal-error" role="alert">
            {formError}
          </p>
        )}

        <div className="bp-modal-foot">
          <button type="button" className="bp-btn" onClick={onClose}>
            取消
          </button>
          <button type="submit" className="bp-btn primary" disabled={saving}>
            {saving ? '保存中…' : isEditing ? '保存' : '创建'}
          </button>
        </div>
      </form>
    </div>
  );
};
