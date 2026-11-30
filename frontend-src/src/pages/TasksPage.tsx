import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { tagsApi, tasksApi } from '../api';
import { SplitPane } from '../components/SplitPane';
import type { Artifact, TaskRecord, TaskType } from '../types';
import { ArtifactPreviewModal } from '../features/tasks/ArtifactPreviewModal';
import {
  batchName,
  executionStatusLabel,
  FEATURE_META,
  FEATURE_TYPES,
  formatShortTime,
  getRowTitle,
  getTaskSummary,
  INSPECTION_VERDICT_LABELS,
  RETRYABLE_STATUSES,
  shortId,
  tagColor,
  TYPE_SHORT_LABELS,
} from '../features/tasks/constants';
import type { CreateTaskSuccessResult } from '../features/tasks/CreateTaskForm';
import { CreateTaskModal } from '../features/tasks/CreateTaskModal';
import { TaskDetailPanel } from '../features/tasks/TaskDetailPanel';
import '../features/tasks/tasks.css';

const TYPE_NAV_TABS: Array<{ key: '' | TaskType; label: string }> = [
  { key: '', label: '全部任务' },
  { key: 'WEB_DIGEST', label: '网页资料整理' },
  { key: 'WEB_COMPARE', label: '网页对比' },
  { key: 'CSV_ANALYSIS', label: 'CSV 数据分析' },
  { key: 'REPO_CHECK', label: '代码仓库体检' },
  { key: 'WEB_ACCEPTANCE', label: '网页检查与验收' },
];

const STATUS_TABS: Array<{ key: string; label: string; countKey: (c: Record<string, number>) => number }> = [
  { key: '', label: '全部', countKey: (c) => c.total ?? 0 },
  { key: 'PENDING,RUNNING', label: '进行中', countKey: (c) => (c.PENDING ?? 0) + (c.RUNNING ?? 0) },
  { key: 'SUCCESS', label: '成功', countKey: (c) => c.SUCCESS ?? 0 },
  { key: 'FAILED,TIMEOUT', label: '失败', countKey: (c) => (c.FAILED ?? 0) + (c.TIMEOUT ?? 0) },
  { key: 'CANCELLED', label: '已取消', countKey: (c) => c.CANCELLED ?? 0 },
];

const POLL_INTERVAL_MS = 3000;

export const TasksPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();

  const rawType = searchParams.get('type') || '';
  const activeType: '' | TaskType = FEATURE_TYPES.includes(rawType as TaskType)
    ? (rawType as TaskType)
    : '';
  const initialQ = searchParams.get('q') || '';
  const urlTaskParam = searchParams.get('task') || searchParams.get('task_id') || null;

  // List & filter state
  const [searchInput, setSearchInput] = useState(initialQ);
  const [query, setQuery] = useState(initialQ);
  const [statusFilter, setStatusFilter] = useState('');
  const [batchFilter, setBatchFilter] = useState('');
  const [tagFilter, setTagFilter] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  // Server data
  const [items, setItems] = useState<TaskRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [pages, setPages] = useState(1);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [availableTags, setAvailableTags] = useState<string[]>([]);
  const [loadingList, setLoadingList] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);

  // Selection state
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());

  // Detail state & stale-response guards
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(urlTaskParam);
  const [detailTask, setDetailTask] = useState<TaskRecord | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const selectedTaskIdRef = useRef<string | null>(selectedTaskId);
  const detailTaskRef = useRef<TaskRecord | null>(detailTask);
  const lastRequestedDetailIdRef = useRef<string | null>(null);
  const detailReqSeqRef = useRef(0);
  const listReqSeqRef = useRef(0);
  const lastDetailSigRef = useRef('');

  // Modals
  const [createOpen, setCreateOpen] = useState(false);
  const [previewArtifact, setPreviewArtifact] = useState<Artifact | null>(null);

  // Keep refs synced
  useEffect(() => {
    selectedTaskIdRef.current = selectedTaskId;
  }, [selectedTaskId]);

  useEffect(() => {
    detailTaskRef.current = detailTask;
  }, [detailTask]);

  // Sync URL ?q= changes into search state
  useEffect(() => {
    const qParam = searchParams.get('q') || '';
    setSearchInput(qParam);
    setQuery(qParam);
    setPage(1);
  }, [searchParams.get('q')]);

  // Debounce search input -> query
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQuery((prev) => {
        const trimmed = searchInput.trim();
        if (prev !== trimmed) {
          setPage(1);
          return trimmed;
        }
        return prev;
      });
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  // Load user tags once for tag filter chips
  useEffect(() => {
    let cancelled = false;
    tagsApi
      .list()
      .then((rows) => {
        if (!cancelled && Array.isArray(rows)) {
          setAvailableTags(rows.map((r) => r.name));
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const closeDetail = useCallback(() => {
    // Increment request sequence so any in-flight detail fetch is discarded
    detailReqSeqRef.current += 1;
    selectedTaskIdRef.current = null;
    detailTaskRef.current = null;
    lastRequestedDetailIdRef.current = null;
    lastDetailSigRef.current = '';
    setSelectedTaskId(null);
    setDetailTask(null);
    setDetailLoading(false);
    setDetailError(null);
    setSearchParams(
      (prev) => {
        if (!prev.has('task') && !prev.has('task_id')) return prev;
        const next = new URLSearchParams(prev);
        next.delete('task');
        next.delete('task_id');
        return next;
      },
      { replace: true },
    );
  }, [setSearchParams]);

  const fetchTaskDetail = useCallback(async (taskId: string, silent = false) => {
    const reqSeq = ++detailReqSeqRef.current;
    lastRequestedDetailIdRef.current = taskId;
    if (!silent) {
      setDetailLoading(true);
      setDetailError(null);
    }
    try {
      const data = await tasksApi.get(taskId);
      // Stale-response guard: ignore if user closed detail or selected another task
      if (reqSeq !== detailReqSeqRef.current || selectedTaskIdRef.current !== taskId) {
        return;
      }
      lastDetailSigRef.current = JSON.stringify(data);
      detailTaskRef.current = data;
      setDetailTask(data);
      setDetailError(null);
    } catch (err: unknown) {
      if (reqSeq !== detailReqSeqRef.current || selectedTaskIdRef.current !== taskId) {
        return;
      }
      setDetailError(err instanceof Error ? err.message : '加载任务详情失败');
    } finally {
      if (reqSeq === detailReqSeqRef.current) {
        setDetailLoading(false);
      }
    }
  }, []);

  const selectTask = useCallback(
    (taskId: string) => {
      selectedTaskIdRef.current = taskId;
      setSelectedTaskId(taskId);
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.set('task', taskId);
          next.delete('task_id');
          return next;
        },
        { replace: true },
      );
      void fetchTaskDetail(taskId, false);
    },
    [fetchTaskDetail, setSearchParams],
  );

  // Reactively sync ?task= / ?task_id= deep links (including notification clicks while already on TasksPage)
  useEffect(() => {
    if (!urlTaskParam) return;
    if (
      selectedTaskIdRef.current === urlTaskParam &&
      lastRequestedDetailIdRef.current === urlTaskParam
    ) {
      return;
    }
    selectedTaskIdRef.current = urlTaskParam;
    setSelectedTaskId(urlTaskParam);
    void fetchTaskDetail(urlTaskParam, false);
  }, [urlTaskParam, fetchTaskDetail]);

  // Escape closes detail panel only when no modal/dialog is open (guards KbIngestModal & CSV lightbox too)
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      if (createOpen || previewArtifact || !selectedTaskIdRef.current) return;
      if (document.querySelector('[role="dialog"][aria-modal="true"]')) return;
      closeDetail();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [closeDetail, createOpen, previewArtifact]);

  const effectiveTaskTypeParam = useMemo(() => {
    if (activeType === 'WEB_DIGEST') return 'WEB_DIGEST,WEB_COMPARE';
    return activeType || undefined;
  }, [activeType]);

  const fetchTasks = useCallback(
    async (silent = false) => {
      const reqSeq = ++listReqSeqRef.current;
      if (!silent) setLoadingList(true);
      try {
        const res = await tasksApi.list({
          q: query || undefined,
          status: statusFilter || undefined,
          task_type: effectiveTaskTypeParam,
          page,
          page_size: pageSize,
        });
        if (reqSeq !== listReqSeqRef.current) return;

        // If last item on last page was deleted, step back to new last page
        if (res.items.length === 0 && res.total > 0 && res.page > res.pages) {
          setPage(res.pages);
          return;
        }

        setItems(res.items);
        setTotal(res.total);
        setPages(Math.max(1, res.pages));
        setCounts(res.counts || {});
        setListError(null);

        // Refresh open detail when its list entry changed OR when it is still PENDING/RUNNING (even if off-page)
        const currentOpenId = selectedTaskIdRef.current;
        if (currentOpenId && detailTaskRef.current !== null) {
          const matched = res.items.find((item) => item.id === currentOpenId);
          const openStatus = detailTaskRef.current.status;
          const isOpenActive = openStatus === 'PENDING' || openStatus === 'RUNNING';
          if (matched) {
            const sig = JSON.stringify(matched);
            if (sig !== lastDetailSigRef.current || isOpenActive) {
              void fetchTaskDetail(currentOpenId, true);
            }
          } else if (isOpenActive) {
            void fetchTaskDetail(currentOpenId, true);
          }
        }
      } catch (err: unknown) {
        if (reqSeq !== listReqSeqRef.current) return;
        setListError(err instanceof Error ? err.message : '无法加载任务列表');
      } finally {
        if (reqSeq === listReqSeqRef.current && !silent) {
          setLoadingList(false);
        }
      }
    },
    [effectiveTaskTypeParam, fetchTaskDetail, page, pageSize, query, statusFilter],
  );

  // Initial load + polling every 3s
  useEffect(() => {
    void fetchTasks(false);
    const interval = window.setInterval(() => {
      if (!document.hidden) {
        void fetchTasks(true);
      }
    }, POLL_INTERVAL_MS);

    const onVisibility = () => {
      if (!document.hidden) {
        void fetchTasks(true);
      }
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [fetchTasks]);

  // Collect batch names & tags from current page for client-side refinement chips
  const visibleBatches = useMemo(() => {
    const set = new Set<string>();
    for (const item of items) {
      const b = batchName(item);
      if (b) set.add(b);
    }
    return Array.from(set);
  }, [items]);

  const allTagChips = useMemo(() => {
    const set = new Set<string>(availableTags);
    for (const item of items) {
      for (const t of item.tags || []) set.add(t);
    }
    return Array.from(set);
  }, [availableTags, items]);

  const displayedItems = useMemo(() => {
    return items.filter((item) => {
      if (batchFilter && batchName(item) !== batchFilter) return false;
      if (tagFilter && !(item.tags || []).includes(tagFilter)) return false;
      return true;
    });
  }, [batchFilter, items, tagFilter]);

  const handleTypeSwitch = (nextType: '' | TaskType) => {
    setPage(1);
    setBatchFilter('');
    setTagFilter('');
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      if (nextType) next.set('type', nextType);
      else next.delete('type');
      return next;
    });
  };

  // Row & Detail actions
  const handleCancel = async (task: TaskRecord) => {
    const hint =
      task.status === 'RUNNING'
        ? '运行中的任务会在当前步骤结束后停止。'
        : '任务尚未开始，将立即取消。';
    if (!window.confirm(`确定取消任务 ${shortId(task.id)}？\n${hint}`)) return;
    try {
      await tasksApi.cancel(task.id);
      setStatusBanner(`已请求取消 ${shortId(task.id)}`);
    } catch (err: unknown) {
      setStatusBanner(err instanceof Error ? err.message : '取消失败');
    }
    await fetchTasks(false);
    if (selectedTaskIdRef.current === task.id) {
      await fetchTaskDetail(task.id, true);
    }
  };

  const handleRetry = async (task: TaskRecord) => {
    if (!window.confirm(`确定重试任务 ${shortId(task.id)}？\n将创建一个新的执行记录，原记录保留。`)) {
      return;
    }
    try {
      const created = await tasksApi.retry(task.id);
      setStatusBanner(`已创建重试任务 ${shortId(created.id)}`);
      selectTask(created.id);
    } catch (err: unknown) {
      setStatusBanner(err instanceof Error ? err.message : '重试失败');
    }
    await fetchTasks(false);
  };

  const handleRerunBatch = async (task: TaskRecord) => {
    const name = batchName(task) || '当前批次';
    if (!window.confirm(`重跑“${name}”？\n会按原地址重新创建一批任务，历史记录保留。`)) return;
    try {
      const batchId = String(task.params?._batch_id || '');
      const listed = await tasksApi.list({ q: batchId, page_size: 100 });
      const targets = Array.from(
        new Set(
          listed.items
            .map((item) => String(item.params?.repo_url || item.params?.url || '').trim())
            .filter(Boolean),
        ),
      );
      if (!targets.length) throw new Error('批次里没有可重跑的地址');
      const hasInspectionChecks =
        task.task_type === 'WEB_ACCEPTANCE' &&
        Array.isArray(task.params?.checks) &&
        task.params.checks.length > 0;
      const created = await tasksApi.createBatch({
        task_type: task.task_type,
        targets,
        batch_name: batchName(task),
        ...(hasInspectionChecks
          ? {
              inspection_params: {
                checks: task.params.checks,
                check_options: task.params.check_options,
                expected_title: task.params.expected_title,
              },
            }
          : {}),
      });
      setSearchInput(created.batch_id);
      setQuery(created.batch_id);
      setPage(1);
      setStatusBanner(`已重跑批次，共创建 ${created.created} 个任务`);
    } catch (err: unknown) {
      setStatusBanner(err instanceof Error ? err.message : '重跑批次失败');
    }
  };

  const handleRerunInspection = async (task: TaskRecord) => {
    try {
      const params = { ...(task.params || {}) };
      delete params._batch_id;
      delete params._batch_name;
      const created = await tasksApi.create({ task_type: 'WEB_ACCEPTANCE', params });
      setStatusBanner(`已按原配置重新创建检查任务 ${shortId(created.id)}`);
      selectTask(created.id);
      await fetchTasks(false);
    } catch (err: unknown) {
      setStatusBanner(err instanceof Error ? err.message : '重跑检查失败');
    }
  };

  const handleBatchDelete = async () => {
    const ids = Array.from(selectedIds);
    if (!ids.length) return;
    if (
      !window.confirm(
        `确定删除选中的 ${ids.length} 个任务？\n等待中和运行中的任务会被跳过，产物目录一并删除。`,
      )
    ) {
      return;
    }
    try {
      const res = await tasksApi.batchDelete({ task_ids: ids });
      setStatusBanner(`已删除 ${res.deleted} 个任务，跳过 ${res.skipped.length} 个`);
      setSelectedIds(new Set());
      if (selectedTaskIdRef.current && ids.includes(selectedTaskIdRef.current) && res.deleted > 0) {
        closeDetail();
      }
    } catch (err: unknown) {
      setStatusBanner(err instanceof Error ? err.message : '批量删除失败');
    }
    await fetchTasks(false);
  };

  const handleCleanupHistory = async () => {
    if (!window.confirm('确定清理 7 天前的已结束任务？\n该操作会同时删除任务产物，且不可撤销。')) {
      return;
    }
    try {
      const res = await tasksApi.cleanup({ older_than_days: 7 });
      setStatusBanner(`已清理 ${res.deleted} 个历史任务`);
      setSelectedIds(new Set());
    } catch (err: unknown) {
      setStatusBanner(err instanceof Error ? err.message : '清理失败');
    }
    await fetchTasks(false);
  };

  const handleCreateSuccess = (result: CreateTaskSuccessResult) => {
    if (result.kind === 'batch' && result.batchId) {
      setSearchInput(result.batchId);
      setQuery(result.batchId);
      setPage(1);
      setStatusBanner(`批次创建完成（${result.batchId}）`);
    } else if (result.taskId) {
      selectTask(result.taskId);
      setStatusBanner(`已创建任务 ${shortId(result.taskId)}`);
    }
    void fetchTasks(false);
  };

  // Page selection checkbox state
  const pageIds = displayedItems.map((t) => t.id);
  const selectedOnPage = pageIds.filter((id) => selectedIds.has(id)).length;
  const allOnPageSelected = pageIds.length > 0 && selectedOnPage === pageIds.length;

  const toggleSelectAllOnPage = (checked: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const id of pageIds) {
        if (checked) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  };

  const toggleSelectRow = (id: string, checked: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  const selectedArray = Array.from(selectedIds);
  const createDefaultType: TaskType = activeType || 'WEB_DIGEST';
  const createButtonLabel =
    activeType && FEATURE_META[activeType] ? `＋ ${FEATURE_META[activeType].createLabel}` : '＋ 新建任务';

  const leftListPane = (
    <div className="tp-list-pane">
      {/* Filters Toolbar */}
      <div className="tp-toolbar">
        <div className="tp-toolbar-row">
          <div className="tp-status-tabs" role="tablist" aria-label="按状态筛选">
            {STATUS_TABS.map((tab) => (
              <button
                key={tab.key || 'all'}
                type="button"
                role="tab"
                aria-selected={statusFilter === tab.key}
                className={`tp-status-tab ${statusFilter === tab.key ? 'is-active' : ''}`}
                onClick={() => {
                  setStatusFilter(tab.key);
                  setPage(1);
                }}
              >
                <span>{tab.label}</span>
                <span className="tp-status-count">{tab.countKey(counts)}</span>
              </button>
            ))}
          </div>
        </div>

        <div className="tp-toolbar-row">
          <input
            type="search"
            className="tp-search-input"
            aria-label="搜索任务"
            placeholder="搜索标题、地址、批次号或任务 ID…"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
          />
          <select
            className="tp-select"
            aria-label="每页数量"
            value={pageSize}
            onChange={(e) => {
              setPageSize(Number(e.target.value) || 20);
              setPage(1);
            }}
          >
            <option value={10}>10 / 页</option>
            <option value={20}>20 / 页</option>
            <option value={50}>50 / 页</option>
          </select>
          <button
            type="button"
            className="tp-btn small"
            disabled={loadingList}
            onClick={() => void fetchTasks(false)}
          >
            刷新
          </button>
        </div>

        {(visibleBatches.length > 0 || allTagChips.length > 0) && (
          <div className="tp-filter-chips">
            {visibleBatches.length > 0 && (
              <>
                <span className="tp-filter-label">批次：</span>
                {visibleBatches.map((b) => (
                  <button
                    key={b}
                    type="button"
                    className={`tp-chip-btn ${batchFilter === b ? 'is-active' : ''}`}
                    onClick={() => setBatchFilter((prev) => (prev === b ? '' : b))}
                  >
                    {b}
                  </button>
                ))}
              </>
            )}
            {allTagChips.length > 0 && (
              <>
                <span className="tp-filter-label">标签：</span>
                {allTagChips.slice(0, 10).map((t) => (
                  <button
                    key={t}
                    type="button"
                    className={`tp-chip-btn ${tagFilter === t ? 'is-active' : ''}`}
                    onClick={() => setTagFilter((prev) => (prev === t ? '' : t))}
                  >
                    #{t}
                  </button>
                ))}
              </>
            )}
            {(batchFilter || tagFilter) && (
              <button
                type="button"
                className="tp-btn small ghost"
                onClick={() => {
                  setBatchFilter('');
                  setTagFilter('');
                }}
              >
                清除筛选
              </button>
            )}
          </div>
        )}
      </div>

      {/* Batch Selection Bar */}
      <div className="tp-selection-bar">
        <div className="tp-selection-left">
          <label className="tp-checkline">
            <input
              type="checkbox"
              aria-label="全选当前页"
              checked={allOnPageSelected}
              disabled={pageIds.length === 0}
              onChange={(e) => toggleSelectAllOnPage(e.target.checked)}
            />
            <span>已选 {selectedIds.size} 项</span>
          </label>
        </div>
        <div className="tp-selection-actions">
          <a
            className="tp-btn small"
            href={selectedArray.length ? tasksApi.batchArchiveUrl(selectedArray) : undefined}
            aria-disabled={selectedArray.length === 0}
            onClick={(e) => {
              if (selectedArray.length === 0) e.preventDefault();
            }}
          >
            下载选中产物
          </a>
          <button
            type="button"
            className="tp-btn small danger"
            disabled={selectedIds.size === 0}
            onClick={() => void handleBatchDelete()}
          >
            批量删除
          </button>
          <button type="button" className="tp-btn small" onClick={() => void handleCleanupHistory()}>
            清理 7 天前
          </button>
        </div>
      </div>

      {/* Status / Meta Bar */}
      <div className="tp-meta-bar">
        <span>
          共 {total} 个任务
          {query || statusFilter || activeType || batchFilter || tagFilter ? ' · 已筛选' : ''}
        </span>
        {statusBanner && <span>{statusBanner}</span>}
      </div>

      {/* List Rows */}
      <div className="tp-list-scroll" data-testid="task-list">
        {listError ? (
          <div className="tp-empty-state">
            <strong>无法加载任务</strong>
            <span>{listError}</span>
          </div>
        ) : displayedItems.length === 0 ? (
          <div className="tp-empty-state">
            <strong>{loadingList ? '正在加载任务…' : query || statusFilter || batchFilter || tagFilter ? '没有匹配的任务' : '暂无任务'}</strong>
            <span>
              {loadingList
                ? '请稍候'
                : query || statusFilter || batchFilter || tagFilter
                  ? '换一个关键词、标签或状态再试。'
                  : '点击右上角“新建任务”开始执行。'}
            </span>
          </div>
        ) : (
          displayedItems.map((task) => {
            const summary = getTaskSummary(task);
            const isV2Inspection =
              task.task_type === 'WEB_ACCEPTANCE' && summary.report_version === 2;
            const overallVerdict = isV2Inspection ? String(summary.overall || '') : '';
            const issueCount = isV2Inspection && Array.isArray(summary.issues) ? summary.issues.length : 0;
            const bName = batchName(task);

            return (
              <div
                key={task.id}
                className="tp-task-row"
                data-task-id={task.id}
                aria-current={task.id === selectedTaskId ? 'true' : 'false'}
                onClick={(e) => {
                  if ((e.target as HTMLElement).closest('input, button, a')) return;
                  selectTask(task.id);
                }}
              >
                <input
                  type="checkbox"
                  aria-label={`选择任务 ${shortId(task.id)}`}
                  checked={selectedIds.has(task.id)}
                  onChange={(e) => toggleSelectRow(task.id, e.target.checked)}
                />

                <button
                  type="button"
                  className="tp-task-main"
                  onClick={() => selectTask(task.id)}
                >
                  <div className="tp-task-title-line">
                    <span className="tp-task-title">{getRowTitle(task, activeType)}</span>
                    {bName && <span className="tp-batch-chip">{bName}</span>}
                    {isV2Inspection && overallVerdict && (
                      <span
                        className="tp-verdict-badge"
                        data-verdict={overallVerdict}
                        data-testid={`verdict-badge-${task.id}`}
                      >
                        {overallVerdict} · {INSPECTION_VERDICT_LABELS[overallVerdict] || overallVerdict}
                      </span>
                    )}
                  </div>

                  {task.tags && task.tags.length > 0 && (
                    <div className="tp-task-tags">
                      {task.tags.slice(0, 4).map((tag) => (
                        <span key={tag} className="tp-tag-chip" data-color={tagColor(tag)}>
                          {tag}
                        </span>
                      ))}
                      {task.tags.length > 4 && (
                        <span className="tp-tag-chip">+{task.tags.length - 4}</span>
                      )}
                    </div>
                  )}

                  <div className="tp-task-meta">
                    <span>
                      {shortId(task.id)}
                      {task.attempt > 1 ? ` · 第 ${task.attempt} 次尝试` : ''}
                    </span>
                    <span>{TYPE_SHORT_LABELS[task.task_type] || task.task_type}</span>
                    <span>{task.steps.length} 步</span>
                    {isV2Inspection && <span>{issueCount} 个问题</span>}
                  </div>
                </button>

                <span className="tp-row-time">{formatShortTime(task.created_at)}</span>

                <span className="tp-status-badge" data-status={task.status}>
                  {executionStatusLabel(task)}
                </span>

                <div className="tp-row-actions">
                  {(task.status === 'PENDING' || task.status === 'RUNNING') && (
                    <button
                      type="button"
                      className="tp-btn small danger"
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleCancel(task);
                      }}
                    >
                      取消
                    </button>
                  )}
                  {RETRYABLE_STATUSES.has(task.status) && (
                    <button
                      type="button"
                      className="tp-btn small"
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleRetry(task);
                      }}
                    >
                      重试
                    </button>
                  )}
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* Pagination */}
      <div className="tp-pagination">
        <span>
          第 {page} / {pages} 页 · 共 {total} 项
        </span>
        <div style={{ display: 'flex', gap: 6 }}>
          <button
            type="button"
            className="tp-btn small"
            disabled={page <= 1}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
          >
            上一页
          </button>
          <button
            type="button"
            className="tp-btn small"
            disabled={page >= pages}
            onClick={() => setPage((p) => Math.min(pages, p + 1))}
          >
            下一页
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="tp-page" data-testid="tasks-page">
      <div className="tp-subnav">
        <div className="tp-type-tabs" role="tablist" aria-label="任务类型导航">
          {TYPE_NAV_TABS.map((tab) => (
            <button
              key={tab.key || 'ALL'}
              type="button"
              role="tab"
              aria-selected={activeType === tab.key}
              className={`tp-type-tab ${activeType === tab.key ? 'is-active' : ''}`}
              onClick={() => handleTypeSwitch(tab.key)}
            >
              {tab.label}
            </button>
          ))}
        </div>
        <div className="tp-subnav-actions">
          <Link
            to={activeType ? `/create_task.html?type=${activeType}` : '/create_task.html'}
            className="tp-btn small"
          >
            独立创建页
          </Link>
          <button type="button" className="tp-btn primary small" onClick={() => setCreateOpen(true)}>
            {createButtonLabel}
          </button>
        </div>
      </div>

      <div className="tp-split-container">
        <SplitPane
          id="tasks"
          left={leftListPane}
          right={
            <TaskDetailPanel
              task={detailTask}
              loading={detailLoading}
              error={detailError}
              onClose={closeDetail}
              onCancel={(t) => void handleCancel(t)}
              onRetry={(t) => void handleRetry(t)}
              onRerunBatch={(t) => void handleRerunBatch(t)}
              onRerunInspection={(t) => void handleRerunInspection(t)}
              onPreviewArtifact={(a) => setPreviewArtifact(a)}
            />
          }
          rightOpen={Boolean(selectedTaskId)}
          initialLeftWidth={460}
          minLeftWidth={280}
          onCollapseRight={closeDetail}
        />
      </div>

      <CreateTaskModal
        open={createOpen}
        defaultType={createDefaultType}
        lockType={Boolean(activeType)}
        onClose={() => setCreateOpen(false)}
        onSuccess={handleCreateSuccess}
      />

      <ArtifactPreviewModal artifact={previewArtifact} onClose={() => setPreviewArtifact(null)} />
    </div>
  );
};
