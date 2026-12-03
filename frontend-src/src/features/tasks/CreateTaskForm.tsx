import React, { useRef, useState } from 'react';
import { tagsApi, tasksApi } from '../../api';
import type { TaskType, CreateTaskRequest, BatchCreateRequest } from '../../types';
import {
  FEATURE_META,
  FEATURE_TYPES,
  formatSize,
  INSPECTION_GOALS,
  PRESET_COMPARE_DIMENSIONS,
  PRESET_TAGS,
  READING_GOALS,
} from './constants';

export interface CreateTaskSuccessResult {
  kind: 'single' | 'batch';
  taskType: TaskType;
  taskId?: string;
  batchId?: string;
}

export type TaskDraft = { schema_version: 1; task_type: TaskType; tags: string[] } & (
  { mode: 'single'; payload: CreateTaskRequest } |
  { mode: 'batch'; payload: BatchCreateRequest } |
  { mode: 'csv'; files: File[] }
);
class DraftSaved extends Error {}

export interface CreateTaskFormProps {
  defaultType?: TaskType;
  lockType?: boolean;
  onSuccess: (result: CreateTaskSuccessResult) => void;
  onCancel?: () => void;
  onDraft?: (draft: TaskDraft) => void;
  draftSubmitLabel?: string;
  defaultDigestMode?: 'single' | 'compare' | 'deep_research';
  lockDigestMode?: boolean;
}

interface FieldRow {
  name: string;
  description: string;
}

interface InspectionOptionsState {
  expected_domain: string;
  expected_path: string;
  allow_cross_domain: boolean;
  expected_text: string;
  forbidden_text: string;
  first_screen_only: boolean;
  ignore_images: string;
  forbidden_errors: string;
  ignore_errors: string;
  critical_request: string;
  require_request: boolean;
  ignore_requests: string;
  layout_ignore: string;
  samples: string;
  metric: string;
  threshold_ms: string;
  expected_title: string;
  title_mode: string;
  selector: string;
  status_codes: string;
  wait_seconds: string;
  observe_seconds: string;
  scroll_steps: string;
  description: string;
}

const DEFAULT_INSPECTION_OPTIONS: InspectionOptionsState = {
  expected_domain: '',
  expected_path: '',
  allow_cross_domain: false,
  expected_text: '',
  forbidden_text: '',
  first_screen_only: false,
  ignore_images: '',
  forbidden_errors: '',
  ignore_errors: '',
  critical_request: '',
  require_request: true,
  ignore_requests: '',
  layout_ignore: '',
  samples: '1',
  metric: 'dom_ms',
  threshold_ms: '',
  expected_title: '',
  title_mode: 'exact',
  selector: '',
  status_codes: '',
  wait_seconds: '',
  observe_seconds: '',
  scroll_steps: '',
  description: '',
};

const OptionalBadge: React.FC = () => <span className="tp-optional-tag">选填</span>;

const BASIC_INSPECTION_CHECKS = ['navigation', 'content', 'images'];
const ALL_SEVEN_CHECKS = [
  'navigation',
  'content',
  'images',
  'console',
  'network',
  'responsive',
  'performance',
];

export const CreateTaskForm: React.FC<CreateTaskFormProps> = ({
  defaultType = 'WEB_DIGEST',
  lockType = false,
  onSuccess,
  onCancel,
  onDraft,
  draftSubmitLabel = '保存任务草稿',
  defaultDigestMode = 'single',
  lockDigestMode = false,
}) => {
  const [taskType, setTaskType] = useState<TaskType>(defaultType);
  const [digestMode, setDigestMode] = useState<'single' | 'compare' | 'deep_research'>(defaultDigestMode);

  // Shared URL / batch / tags state
  const [url, setUrl] = useState('');
  const [batchOpen, setBatchOpen] = useState(false);
  const [batchTargets, setBatchTargets] = useState('');
  const [batchName, setBatchName] = useState('');
  const [tags, setTags] = useState<string[]>([]);
  const [tagInput, setTagInput] = useState('');

  // WEB_DIGEST specific
  const [readingGoal, setReadingGoal] = useState('');
  const [customGoal, setCustomGoal] = useState('');
  const [extractionMode, setExtractionMode] = useState<'free' | 'fields'>('free');
  const [fieldRows, setFieldRows] = useState<FieldRow[]>([{ name: '', description: '' }]);
  const [researchGoal, setResearchGoal] = useState('');
  const [researchSeedUrls, setResearchSeedUrls] = useState('');

  // WEB_COMPARE specific
  const [compareUrls, setCompareUrls] = useState('');
  const [compareDimensions, setCompareDimensions] = useState<string[]>([...PRESET_COMPARE_DIMENSIONS]);
  const [customDimensions, setCustomDimensions] = useState('');

  // CSV_ANALYSIS specific
  const [csvFiles, setCsvFiles] = useState<File[]>([]);
  const [csvNotice, setCsvNotice] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // REPO_CHECK specific
  const [repoUrl, setRepoUrl] = useState('');
  const [repoInstallDeps, setRepoInstallDeps] = useState(true);
  const [repoAllowVersionMismatch, setRepoAllowVersionMismatch] = useState(true);
  const [repoGenerateWiki, setRepoGenerateWiki] = useState(true);

  // WEB_ACCEPTANCE specific
  const [inspectionChecks, setInspectionChecks] = useState<string[]>([...BASIC_INSPECTION_CHECKS]);
  const [inspectOpts, setInspectOpts] = useState<InspectionOptionsState>({
    ...DEFAULT_INSPECTION_OPTIONS,
  });

  // Form submission state
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const updateInspectOpt = <K extends keyof InspectionOptionsState>(
    key: K,
    value: InspectionOptionsState[K],
  ) => {
    setInspectOpts((prev) => ({ ...prev, [key]: value }));
  };

  const addTag = (raw: string) => {
    const trimmed = raw.trim();
    if (!trimmed || tags.length >= 8 || tags.includes(trimmed)) return;
    setTags((prev) => [...prev, trimmed]);
  };

  const toggleTag = (name: string) => {
    setTags((prev) =>
      prev.includes(name) ? prev.filter((item) => item !== name) : prev.length < 8 ? [...prev, name] : prev,
    );
  };

  const handleIncomingCsvFiles = (incoming: File[]) => {
    const rejected: string[] = [];
    setCsvFiles((prev) => {
      const next = [...prev];
      for (const file of incoming) {
        if (next.length >= 5) {
          rejected.push('最多 5 个文件');
          break;
        }
        if (!file.name.toLowerCase().endsWith('.csv')) {
          rejected.push('仅支持 .csv');
          continue;
        }
        if (file.size > 5 * 1024 * 1024) {
          rejected.push('单个文件不能超过 5 MB');
          continue;
        }
        if (next.some((existing) => existing.name === file.name)) {
          rejected.push('已跳过重名文件');
          continue;
        }
        next.push(file);
      }
      return next;
    });
    setCsvNotice(rejected.length ? Array.from(new Set(rejected)).join(' · ') : null);
  };

  const toggleInspectionCheck = (id: string) => {
    setInspectionChecks((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    );
  };

  const toggleCompareDimension = (dim: string) => {
    setCompareDimensions((prev) =>
      prev.includes(dim) ? prev.filter((item) => item !== dim) : [...prev, dim],
    );
  };

  const saveFieldTemplate = () => {
    const cleaned = fieldRows.filter((r) => r.name.trim());
    if (!cleaned.length) return;
    const tplName = window.prompt('模板名称', '竞赛信息模板');
    if (!tplName) return;
    try {
      const saved = JSON.parse(window.localStorage.getItem('boxpilot.fieldTemplates') || '{}') as Record<
        string,
        FieldRow[]
      >;
      saved[tplName] = cleaned;
      window.localStorage.setItem('boxpilot.fieldTemplates', JSON.stringify(saved));
    } catch {
      // ignore storage errors
    }
  };

  const applyFieldTemplate = () => {
    try {
      const saved = JSON.parse(window.localStorage.getItem('boxpilot.fieldTemplates') || '{}') as Record<
        string,
        FieldRow[]
      >;
      const names = Object.keys(saved);
      if (!names.length) {
        window.alert('还没有保存过字段模板。');
        return;
      }
      const chosen = window.prompt(`可用模板：${names.join('、')}`, names[0]);
      if (chosen && saved[chosen]) {
        setFieldRows(saved[chosen].map((r) => ({ name: r.name, description: r.description || '' })));
      }
    } catch {
      // ignore storage errors
    }
  };

  const readInspectionPayload = () => {
    if (!inspectionChecks.length) {
      throw new Error('请至少选择一项检查目标。');
    }
    const check_options: Record<string, unknown> = {};
    const addIfSelected = (checkId: string, entries: Array<[string, unknown]>) => {
      if (!inspectionChecks.includes(checkId)) return;
      for (const [k, v] of entries) {
        if (typeof v === 'boolean') {
          check_options[k] = v;
        } else if (typeof v === 'string' && v.trim()) {
          check_options[k] = v.trim();
        }
      }
    };

    addIfSelected('navigation', [
      ['expected_domain', inspectOpts.expected_domain],
      ['expected_path', inspectOpts.expected_path],
      ['allow_cross_domain', inspectOpts.allow_cross_domain],
    ]);
    addIfSelected('content', [
      ['expected_text', inspectOpts.expected_text],
      ['forbidden_text', inspectOpts.forbidden_text],
    ]);
    addIfSelected('images', [
      ['first_screen_only', inspectOpts.first_screen_only],
      ['ignore_images', inspectOpts.ignore_images],
    ]);
    addIfSelected('console', [
      ['forbidden_errors', inspectOpts.forbidden_errors],
      ['ignore_errors', inspectOpts.ignore_errors],
    ]);
    addIfSelected('network', [
      ['critical_request', inspectOpts.critical_request],
      ['require_request', inspectOpts.require_request],
      ['ignore_requests', inspectOpts.ignore_requests],
    ]);
    addIfSelected('responsive', [['layout_ignore', inspectOpts.layout_ignore]]);
    addIfSelected('performance', [
      ['samples', inspectOpts.samples],
      ['metric', inspectOpts.metric],
      ['threshold_ms', inspectOpts.threshold_ms],
    ]);
    addIfSelected('title', [['title_mode', inspectOpts.title_mode]]);

    // Advanced & description
    const advancedKeys: Array<keyof InspectionOptionsState> = [
      'selector',
      'status_codes',
      'wait_seconds',
      'observe_seconds',
      'scroll_steps',
      'description',
    ];
    for (const k of advancedKeys) {
      const val = String(inspectOpts[k] || '').trim();
      if (val) check_options[k] = val;
    }

    const expected_title = inspectionChecks.includes('title') ? inspectOpts.expected_title.trim() : '';
    if (inspectionChecks.includes('title') && !expected_title) {
      throw new Error('请填写预期标题。');
    }

    return { checks: inspectionChecks, check_options, expected_title };
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    setSubmitting(true);

    try {
      // 1. CSV_ANALYSIS
      if (taskType === 'CSV_ANALYSIS') {
        if (!csvFiles.length) throw new Error('请选择要分析的 CSV 文件。');
        if (csvFiles.length > 5) throw new Error('一次最多上传 5 个 CSV 文件。');
        const totalSize = csvFiles.reduce((sum, f) => sum + f.size, 0);
        if (csvFiles.some((f) => f.size > 5 * 1024 * 1024)) throw new Error('单个 CSV 不能超过 5 MB。');
        if (totalSize > 20 * 1024 * 1024) throw new Error('CSV 总大小不能超过 20 MB。');

        const created = await createCsv(csvFiles);
        if (tags.length) {
          await tagsApi.putTaskTags(created.id, tags).catch(() => {});
        }
        onSuccess({ kind: 'single', taskType: 'CSV_ANALYSIS', taskId: created.id });
        return;
      }

      // 2. WEB_COMPARE (or WEB_DIGEST in compare mode)
      if (taskType === 'WEB_COMPARE' || (taskType === 'WEB_DIGEST' && digestMode === 'compare')) {
        const urls = compareUrls
          .split(/\r?\n/)
          .map((line) => line.trim())
          .filter(Boolean);
        if (urls.length < 2) throw new Error('请至少填写两个网页地址。');
        if (urls.length > 10) throw new Error('一次最多对比 10 个网页。');
        const extra = customDimensions
          .split(/[,，]/)
          .map((s) => s.trim())
          .filter(Boolean);
        const dimensions = [...compareDimensions, ...extra].slice(0, 8);

        const created = await createSingle({
          task_type: 'WEB_COMPARE',
          params: { urls, dimensions },
        });
        if (tags.length) {
          await tagsApi.putTaskTags(created.id, tags).catch(() => {});
        }
        onSuccess({
          kind: 'single',
          taskType: taskType === 'WEB_COMPARE' ? 'WEB_COMPARE' : 'WEB_DIGEST',
          taskId: created.id,
        });
        return;
      }

      // 2.5 WEB_DIGEST in bounded deep_research mode
      if (taskType === 'WEB_DIGEST' && digestMode === 'deep_research') {
        const goalText = researchGoal.trim();
        if (!goalText) throw new Error('请填写本次深度研究的目标或核心问题。');
        const seeds = researchSeedUrls
          .split(/\r?\n/)
          .map((line) => line.trim())
          .filter(Boolean)
          .slice(0, 8);
        const created = await createSingle({
          task_type: 'WEB_DIGEST',
          params: {
            mode: 'deep_research',
            research_goal: goalText,
            urls: seeds,
            ...(seeds[0] ? { url: seeds[0] } : {}),
          },
        });
        if (tags.length) {
          await tagsApi.putTaskTags(created.id, tags).catch(() => {});
        }
        onSuccess({ kind: 'single', taskType: 'WEB_DIGEST', taskId: created.id });
        return;
      }

      // 3. Single or Batch for WEB_DIGEST / REPO_CHECK / WEB_ACCEPTANCE
      const primary = taskType === 'REPO_CHECK' ? repoUrl.trim() : url.trim();
      const targets = batchTargets
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean);

      if (!primary && !targets.length) {
        throw new Error(taskType === 'REPO_CHECK' ? '请填写仓库地址。' : '请填写网页地址。');
      }

      const inspectionParams = taskType === 'WEB_ACCEPTANCE' ? readInspectionPayload() : undefined;

      if (targets.length > 0) {
        const mergedTargets = primary && !targets.includes(primary) ? [primary, ...targets] : targets;
        const batch = await createBatch({
          task_type: taskType,
          targets: mergedTargets,
          batch_name: batchName.trim(),
          ...(inspectionParams ? { inspection_params: inspectionParams } : {}),
        });
        if (tags.length) {
          await Promise.all(
            batch.items
              .filter((item) => item.task_id && !item.deduplicated)
              .map((item) => tagsApi.putTaskTags(item.task_id!, tags).catch(() => {})),
          );
        }
        onSuccess({ kind: 'batch', taskType, batchId: batch.batch_id });
        return;
      }

      const params: Record<string, unknown> =
        taskType === 'REPO_CHECK' ? { repo_url: primary } : { url: primary };

      if (taskType === 'REPO_CHECK') {
        params.install_deps = repoInstallDeps;
        params.allow_version_mismatch = repoAllowVersionMismatch;
        params.generate_wiki = repoGenerateWiki;
      }
      if (inspectionParams) {
        Object.assign(params, inspectionParams);
      }
      if (taskType === 'WEB_DIGEST') {
        if (readingGoal === 'custom') {
          if (customGoal.trim()) params.goal = customGoal.trim();
        } else if (readingGoal) {
          params.goal = readingGoal;
        }
        if (extractionMode === 'fields') {
          const seen = new Set<string>();
          const fields: FieldRow[] = [];
          for (const row of fieldRows) {
            const name = row.name.trim();
            if (!name || seen.has(name)) continue;
            seen.add(name);
            fields.push({ name, description: row.description.trim() });
          }
          if (fields.length) params.fields = fields;
        }
      }

      const created = await createSingle({ task_type: taskType, params });
      if (tags.length) {
        await tagsApi.putTaskTags(created.id, tags).catch(() => {});
      }
      onSuccess({ kind: 'single', taskType, taskId: created.id });
    } catch (err: unknown) {
      if (err instanceof DraftSaved) return;
      setError(err instanceof Error ? err.message : '提交任务失败');
    } finally {
      setSubmitting(false);
    }
  };

  async function createSingle(payload: CreateTaskRequest) {
    if (onDraft) { onDraft({ schema_version: 1, task_type: payload.task_type, tags, mode: 'single', payload }); throw new DraftSaved(); }
    return tasksApi.create(payload);
  }
  async function createBatch(payload: BatchCreateRequest) {
    if (onDraft) { onDraft({ schema_version: 1, task_type: payload.task_type, tags, mode: 'batch', payload }); throw new DraftSaved(); }
    return tasksApi.createBatch(payload);
  }
  async function createCsv(files: File[]) {
    if (onDraft) { onDraft({ schema_version: 1, task_type: 'CSV_ANALYSIS', tags, mode: 'csv', files }); throw new DraftSaved(); }
    return tasksApi.createCsv(files);
  }

  const renderTagEditor = () => {
    if (onDraft) return null;
    return (
    <div className="tp-field">
      <span className="tp-field-label">标签 <OptionalBadge /></span>
      <div className="tp-tag-editor">
        <div className="tp-tag-presets">
          {PRESET_TAGS.map((name) => (
            <button
              key={name}
              type="button"
              className={`tp-chip-btn ${tags.includes(name) ? 'is-active' : ''}`}
              onClick={() => toggleTag(name)}
            >
              {name}
            </button>
          ))}
        </div>
        {tags.length > 0 && (
          <div className="tp-task-tags">
            {tags.map((tag) => (
              <span key={tag} className="tp-tag-chip">
                {tag}
                <button
                  type="button"
                  aria-label={`移除标签 ${tag}`}
                  style={{ border: 0, background: 'transparent', cursor: 'pointer', padding: 0 }}
                  onClick={() => toggleTag(tag)}
                >
                  ×
                </button>
              </span>
            ))}
          </div>
        )}
        <input
          type="text"
          value={tagInput}
          placeholder="输入标签后回车，最多 8 个"
          onChange={(e) => setTagInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              addTag(tagInput);
              setTagInput('');
            }
          }}
        />
      </div>
      <small className="tp-field-hint">生活 / 学习 / 工作 可一键选择，也可回车添加，最多 8 个。</small>
    </div>
    );
  };

  const renderCompareSection = () => (
    <>
      <section className="tp-form-group">
        <div className="tp-form-group-head">
          <span className="tp-group-index">01</span>
          <h3>对比链接</h3>
        </div>
        <label className="tp-field">
          <span className="tp-field-label">链接</span>
          <textarea
            rows={4}
            value={compareUrls}
            onChange={(e) => setCompareUrls(e.target.value)}
            placeholder={'https://example.com/a\nhttps://example.com/b'}
          />
          <small className="tp-field-hint">每行一个，2 到 10 个；非法链接会在校验时提示。</small>
        </label>
      </section>

      <section className="tp-form-group">
        <div className="tp-form-group-head">
          <span className="tp-group-index">02</span>
          <h3>对比维度 <OptionalBadge /></h3>
        </div>
        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', marginBottom: 10 }}>
          {PRESET_COMPARE_DIMENSIONS.map((dim) => (
            <label key={dim} className="tp-checkline">
              <input
                type="checkbox"
                checked={compareDimensions.includes(dim)}
                onChange={() => toggleCompareDimension(dim)}
              />
              <span>{dim}</span>
            </label>
          ))}
        </div>
        <label className="tp-field">
          <span className="tp-field-label">补充维度 <OptionalBadge /></span>
          <input
            type="text"
            value={customDimensions}
            onChange={(e) => setCustomDimensions(e.target.value)}
            placeholder="自定义维度，用逗号分隔"
          />
          <small className="tp-field-hint">可选，例如：价格、生态、学习成本。</small>
        </label>
      </section>
    </>
  );

  return (
    <form className="tp-create-form" onSubmit={(e) => void handleSubmit(e)} noValidate>
      {!lockType && (
        <section className="tp-form-group">
          <div className="tp-form-group-head">
            <span className="tp-group-index">00</span>
            <h3>任务类型</h3>
          </div>
          <label className="tp-field">
            <span className="tp-field-label">选择类型</span>
            <select
              aria-label="任务类型"
              value={taskType}
              onChange={(e) => {
                setTaskType(e.target.value as TaskType);
                setError(null);
              }}
            >
              {FEATURE_TYPES.map((t) => (
                <option key={t} value={t}>
                  {FEATURE_META[t]?.title || t}
                </option>
              ))}
            </select>
          </label>
        </section>
      )}

      {/* CSV_ANALYSIS */}
      {taskType === 'CSV_ANALYSIS' && (
        <section className="tp-form-group">
          <div className="tp-form-group-head">
            <span className="tp-group-index">01</span>
            <h3>上传 CSV</h3>
          </div>
          <div
            className={`tp-upload-zone ${isDragging ? 'is-dragging' : ''}`}
            role="button"
            tabIndex={0}
            onClick={() => fileInputRef.current?.click()}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDragging(false);
              handleIncomingCsvFiles(Array.from(e.dataTransfer.files));
            }}
          >
            <strong>{csvFiles.length ? '继续添加 CSV' : '拖拽 CSV 到这里'}</strong>
            <span className="tp-field-hint">或点击选择文件（最多 5 个，单个 ≤ 5 MB，总计 ≤ 20 MB）</span>
            <input
              ref={fileInputRef}
              type="file"
              aria-label="上传 CSV 文件"
              accept=".csv,text/csv"
              multiple
              style={{ display: 'none' }}
              onChange={(e) => {
                if (e.target.files) {
                  handleIncomingCsvFiles(Array.from(e.target.files));
                }
                e.target.value = '';
              }}
            />
          </div>

          {csvNotice && <p className="tp-error-text">{csvNotice}</p>}

          {csvFiles.length > 0 && (
            <div className="tp-file-list">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span className="tp-field-hint">
                  已选 {csvFiles.length} 个文件 ·{' '}
                  {formatSize(csvFiles.reduce((sum, f) => sum + f.size, 0))}
                </span>
                <button
                  type="button"
                  className="tp-btn small ghost"
                  onClick={() => {
                    setCsvFiles([]);
                    setCsvNotice(null);
                  }}
                >
                  清空
                </button>
              </div>
              {csvFiles.map((file, idx) => (
                <div key={file.name} className="tp-file-item">
                  <span>
                    <strong>{file.name}</strong> ({formatSize(file.size)})
                  </span>
                  <button
                    type="button"
                    className="tp-icon-btn"
                    aria-label={`移除 ${file.name}`}
                    onClick={() => setCsvFiles((prev) => prev.filter((_, i) => i !== idx))}
                  >
                    ×
                  </button>
                </div>
              ))}
            </div>
          )}
        </section>
      )}
      {taskType === 'CSV_ANALYSIS' && !onDraft && <section className="tp-form-group">{renderTagEditor()}</section>}

      {/* REPO_CHECK */}
      {taskType === 'REPO_CHECK' && (
        <>
          <section className="tp-form-group">
            <div className="tp-form-group-head">
              <span className="tp-group-index">01</span>
              <h3>仓库信息</h3>
            </div>
            <label className="tp-field">
              <span className="tp-field-label">仓库地址</span>
              <input
                type="text"
                value={repoUrl}
                onChange={(e) => setRepoUrl(e.target.value)}
                placeholder="https://github.com/owner/repo"
              />
              <small className="tp-field-hint">
                只允许可信的代码托管域名；离线演示可直接填入 <code>demo://python</code>。
              </small>
            </label>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
              <button
                type="button"
                className="tp-btn small"
                onClick={() => setRepoUrl('demo://python')}
              >
                使用离线示例 demo://python
              </button>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <label className="tp-checkline">
                <input
                  type="checkbox"
                  checked={repoInstallDeps}
                  onChange={(e) => setRepoInstallDeps(e.target.checked)}
                />
                <span>自动安装仓库依赖与匹配 Python 解释器</span>
              </label>
              <label className="tp-checkline">
                <input
                  type="checkbox"
                  checked={repoAllowVersionMismatch}
                  onChange={(e) => setRepoAllowVersionMismatch(e.target.checked)}
                />
                <span>解释器版本不完全匹配时允许降级试跑</span>
              </label>
              <label className="tp-checkline">
                <input
                  type="checkbox"
                  checked={repoGenerateWiki}
                  onChange={(e) => setRepoGenerateWiki(e.target.checked)}
                />
                <span>生成代码架构导读（DeepWiki：静态骨架 + 有界源码追踪 + 引用校验）</span>
              </label>
            </div>
          </section>

          <section className="tp-form-group">
            <div className="tp-form-group-head">
              <span className="tp-group-index">02</span>
              <h3>批量体检 <OptionalBadge /></h3>
            </div>
            <label className="tp-field">
              <span className="tp-field-label">批量仓库地址 <OptionalBadge /></span>
              <textarea
                rows={3}
                value={batchTargets}
                onChange={(e) => setBatchTargets(e.target.value)}
                placeholder="每行一个仓库地址"
              />
            </label>
            <label className="tp-field">
              <span className="tp-field-label">批次名称 <OptionalBadge /></span>
              <input
                type="text"
                value={batchName}
                onChange={(e) => setBatchName(e.target.value)}
                placeholder="可选，例如：每周代码体检"
              />
            </label>
          </section>

          {!onDraft && <section className="tp-form-group">{renderTagEditor()}</section>}
        </>
      )}

      {/* WEB_COMPARE */}
      {taskType === 'WEB_COMPARE' && (
        <>
          {renderCompareSection()}
          {!onDraft && <section className="tp-form-group">{renderTagEditor()}</section>}
        </>
      )}

      {/* WEB_DIGEST */}
      {taskType === 'WEB_DIGEST' && (
        <>
          {!lockDigestMode && (
            <div className="tp-mode-tabs">
              <button
                type="button"
                className={`tp-mode-tab ${digestMode === 'single' ? 'is-active' : ''}`}
                onClick={() => setDigestMode('single')}
              >
                <strong>单页整理</strong>
                <small>确定性抓正文与截图，低成本单页任务</small>
              </button>
              <button
                type="button"
                className={`tp-mode-tab ${digestMode === 'compare' ? 'is-active' : ''}`}
                onClick={() => setDigestMode('compare')}
              >
                <strong>多页对比</strong>
                <small>2–10 源按维度横向对比与冲突标记</small>
              </button>
              <button
                type="button"
                className={`tp-mode-tab ${digestMode === 'deep_research' ? 'is-active' : ''}`}
                onClick={() => setDigestMode('deep_research')}
              >
                <strong>有界深度研究</strong>
                <small>子问题拆解 + ≤2跳/≤8源交叉验证报告</small>
              </button>
            </div>
          )}

          {digestMode === 'compare' ? (
            renderCompareSection()
          ) : digestMode === 'deep_research' ? (
            <section className="tp-form-group">
              <div className="tp-form-group-head">
                <span className="tp-group-index">01</span>
                <h3>有界深度研究配置</h3>
              </div>
              <label className="tp-field">
                <span className="tp-field-label">研究目标 / 核心问题</span>
                <textarea
                  rows={3}
                  value={researchGoal}
                  onChange={(e) => setResearchGoal(e.target.value)}
                  placeholder="例如：对比 LangGraph 与原生 Python Harness 在单进程工作台中的工程取舍与断点续跑能力"
                />
                <small className="tp-field-hint">
                  系统会自动拆解 3–4 个子问题、安全抓取来源并输出带 [1][2] 观点级引用与信息缺口披露的研究报告。
                </small>
              </label>
              <label className="tp-field">
                <span className="tp-field-label">种子网页地址（建议 1–5 个，每行一个） <OptionalBadge /></span>
                <textarea
                  rows={4}
                  value={researchSeedUrls}
                  onChange={(e) => setResearchSeedUrls(e.target.value)}
                  placeholder={'可留空自动检索，或手动指定来源：\nhttps://example.com/doc-a\nhttps://example.com/doc-b'}
                />
                <small className="tp-field-hint">
                  留空时将自动通过内置公网搜索发现候选来源（也可在服务端配置 Tavily / Serper / Brave 提升覆盖）；全部链接强制通过 SSRF 校验，最多拓展 2 跳、总计不超过 8 篇来源。
                </small>
              </label>
            </section>
          ) : (
            <>
              <section className="tp-form-group">
                <div className="tp-form-group-head">
                  <span className="tp-group-index">01</span>
                  <h3>网页地址</h3>
                </div>
                <label className="tp-field">
                  <span className="tp-field-label">地址</span>
                  <input
                    type="text"
                    value={url}
                    onChange={(e) => setUrl(e.target.value)}
                    placeholder="https://example.com"
                  />
                </label>
              </section>

              <section className="tp-form-group">
                <div className="tp-form-group-head">
                  <span className="tp-group-index">02</span>
                  <h3>批量订阅 <OptionalBadge /></h3>
                </div>
                <button
                  type="button"
                  className="tp-btn small ghost"
                  onClick={() => setBatchOpen((v) => !v)}
                >
                  {batchOpen ? '收起批量订阅' : '＋ 批量订阅多个地址'}
                </button>
                {batchOpen && (
                  <div style={{ marginTop: 10 }}>
                    <label className="tp-field">
                      <span className="tp-field-label">批量地址 <OptionalBadge /></span>
                      <textarea
                        rows={3}
                        value={batchTargets}
                        onChange={(e) => setBatchTargets(e.target.value)}
                        placeholder={'https://example.com/a\nhttps://example.com/b'}
                      />
                      <small className="tp-field-hint">每个地址单独建一个任务；需要合并报告请切到“多页对比”。</small>
                    </label>
                    <label className="tp-field">
                      <span className="tp-field-label">批次名称 <OptionalBadge /></span>
                      <input
                        type="text"
                        value={batchName}
                        onChange={(e) => setBatchName(e.target.value)}
                        placeholder="例如：每周巡检"
                      />
                    </label>
                  </div>
                )}
              </section>

              <section className="tp-form-group">
                <div className="tp-form-group-head">
                  <span className="tp-group-index">03</span>
                  <h3>阅读与抽取 <OptionalBadge /></h3>
                </div>
                <label className="tp-field">
                  <span className="tp-field-label">阅读目标 <OptionalBadge /></span>
                  <select value={readingGoal} onChange={(e) => setReadingGoal(e.target.value)}>
                    {READING_GOALS.map(([val, label]) => (
                      <option key={val || 'none'} value={val}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                {readingGoal === 'custom' && (
                  <label className="tp-field">
                    <span className="tp-field-label">自定义目标 <OptionalBadge /></span>
                    <textarea
                      rows={2}
                      value={customGoal}
                      onChange={(e) => setCustomGoal(e.target.value)}
                      placeholder="例如：只保留部署步骤和失败后的补救措施"
                    />
                  </label>
                )}

                <label className="tp-field">
                  <span className="tp-field-label">抽取方式 <OptionalBadge /></span>
                  <select
                    value={extractionMode}
                    onChange={(e) => setExtractionMode(e.target.value as 'free' | 'fields')}
                  >
                    <option value="free">自由抽取（正文 + 条目）</option>
                    <option value="fields">结构化字段</option>
                  </select>
                </label>

                {extractionMode === 'fields' && (
                  <div style={{ marginTop: 8 }}>
                    {fieldRows.map((row, idx) => (
                      <div key={idx} className="tp-field-row">
                        <input
                          type="text"
                          placeholder="字段名，例如：报名截止"
                          value={row.name}
                          onChange={(e) =>
                            setFieldRows((prev) =>
                              prev.map((r, i) => (i === idx ? { ...r, name: e.target.value } : r)),
                            )
                          }
                        />
                        <input
                          type="text"
                          placeholder="说明，例如：日期，格式 YYYY-MM-DD"
                          value={row.description}
                          onChange={(e) =>
                            setFieldRows((prev) =>
                              prev.map((r, i) => (i === idx ? { ...r, description: e.target.value } : r)),
                            )
                          }
                        />
                        <button
                          type="button"
                          className="tp-icon-btn"
                          aria-label="删除字段"
                          onClick={() => setFieldRows((prev) => prev.filter((_, i) => i !== idx))}
                        >
                          ×
                        </button>
                      </div>
                    ))}
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                      <button
                        type="button"
                        className="tp-btn small"
                        disabled={fieldRows.length >= 12}
                        onClick={() => setFieldRows((prev) => [...prev, { name: '', description: '' }])}
                      >
                        添加字段
                      </button>
                      <button type="button" className="tp-btn small ghost" onClick={saveFieldTemplate}>
                        保存为模板
                      </button>
                      <button type="button" className="tp-btn small ghost" onClick={applyFieldTemplate}>
                        套用模板
                      </button>
                    </div>
                  </div>
                )}
              </section>
            </>
          )}

          {!onDraft && <section className="tp-form-group">{renderTagEditor()}</section>}
        </>
      )}

      {/* WEB_ACCEPTANCE */}
      {taskType === 'WEB_ACCEPTANCE' && (
        <>
          <div className="tp-grid-2">
            <section className="tp-form-group">
              <div className="tp-form-group-head">
                <span className="tp-group-index">01</span>
                <h3>网页地址</h3>
              </div>
              <label className="tp-field">
                <span className="tp-field-label">地址</span>
                <input
                  type="text"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  placeholder="https://example.com"
                />
              </label>
            </section>

            <section className="tp-form-group">
              <div className="tp-form-group-head">
                <span className="tp-group-index">02</span>
                <h3>批次信息 <OptionalBadge /></h3>
              </div>
              <label className="tp-field">
                <span className="tp-field-label">批次名称 <OptionalBadge /></span>
                <input
                  type="text"
                  value={batchName}
                  onChange={(e) => setBatchName(e.target.value)}
                  placeholder="批次名称（可选）"
                />
              </label>
            </section>
          </div>

          <section className="tp-form-group">
            <details>
              <summary style={{ cursor: 'pointer', fontWeight: 600, color: 'var(--primary)' }}>
                展开批量检查多个地址 <OptionalBadge />
              </summary>
              <label className="tp-field" style={{ marginTop: 10 }}>
                <span className="tp-field-label">批量地址 <OptionalBadge /></span>
                <textarea
                  rows={3}
                  value={batchTargets}
                  onChange={(e) => setBatchTargets(e.target.value)}
                  placeholder="每行一个地址，使用相同检查配置，每个地址创建独立任务"
                />
              </label>
            </details>
          </section>

          <section className="tp-form-group">
            <div className="tp-form-group-head">
              <span className="tp-group-index">03</span>
              <h3>检查目标</h3>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
              <button
                type="button"
                className="tp-btn small"
                onClick={() => setInspectionChecks([...BASIC_INSPECTION_CHECKS])}
              >
                基础检查
              </button>
              <button
                type="button"
                className="tp-btn small"
                onClick={() => setInspectionChecks([...ALL_SEVEN_CHECKS])}
              >
                全部检查
              </button>
              <button
                type="button"
                className="tp-btn small"
                onClick={() => setInspectionChecks([])}
              >
                清空选择
              </button>
            </div>
            <div className="tp-grid-2">
              {Object.entries(INSPECTION_GOALS).map(([id, label]) => (
                <label key={id} className="tp-checkline">
                  <input
                    type="checkbox"
                    checked={inspectionChecks.includes(id)}
                    onChange={() => toggleInspectionCheck(id)}
                  />
                  <span>{label}</span>
                </label>
              ))}
            </div>
            <p className="tp-note" style={{ marginTop: 8 }}>
              已选择 {inspectionChecks.length} 类检查；未选项目不计入验收结论。
            </p>
          </section>

          <section className="tp-form-group">
            <div className="tp-form-group-head">
              <span className="tp-group-index">04</span>
              <h3>检查参数 <OptionalBadge /></h3>
            </div>
            <div className="tp-grid-2">
              {inspectionChecks.includes('navigation') && (
                <div className="tp-card">
                  <h4>{INSPECTION_GOALS.navigation}</h4>
                  <label className="tp-field">
                    <span className="tp-field-label">预期最终域名 <OptionalBadge /></span>
                    <input
                      type="text"
                      placeholder="例如 example.com"
                      value={inspectOpts.expected_domain}
                      onChange={(e) => updateInspectOpt('expected_domain', e.target.value)}
                    />
                  </label>
                  <label className="tp-field">
                    <span className="tp-field-label">最终地址应包含 <OptionalBadge /></span>
                    <input
                      type="text"
                      placeholder="可选"
                      value={inspectOpts.expected_path}
                      onChange={(e) => updateInspectOpt('expected_path', e.target.value)}
                    />
                  </label>
                  <label className="tp-checkline">
                    <input
                      type="checkbox"
                      checked={inspectOpts.allow_cross_domain}
                      onChange={(e) => updateInspectOpt('allow_cross_domain', e.target.checked)}
                    />
                    <span>允许跨域跳转</span>
                  </label>
                </div>
              )}

              {inspectionChecks.includes('content') && (
                <div className="tp-card">
                  <h4>{INSPECTION_GOALS.content}</h4>
                  <label className="tp-field">
                    <span className="tp-field-label">应出现的文字 <OptionalBadge /></span>
                    <input
                      type="text"
                      value={inspectOpts.expected_text}
                      onChange={(e) => updateInspectOpt('expected_text', e.target.value)}
                    />
                  </label>
                  <label className="tp-field">
                    <span className="tp-field-label">不应出现的文字 <OptionalBadge /></span>
                    <input
                      type="text"
                      value={inspectOpts.forbidden_text}
                      onChange={(e) => updateInspectOpt('forbidden_text', e.target.value)}
                    />
                  </label>
                </div>
              )}

              {inspectionChecks.includes('images') && (
                <div className="tp-card">
                  <h4>{INSPECTION_GOALS.images}</h4>
                  <label className="tp-checkline" style={{ marginBottom: 8 }}>
                    <input
                      type="checkbox"
                      checked={inspectOpts.first_screen_only}
                      onChange={(e) => updateInspectOpt('first_screen_only', e.target.checked)}
                    />
                    <span>只检查首屏图片</span>
                  </label>
                  <label className="tp-field">
                    <span className="tp-field-label">忽略图片地址 <OptionalBadge /></span>
                    <textarea
                      rows={2}
                      placeholder="每行一个包含文字"
                      value={inspectOpts.ignore_images}
                      onChange={(e) => updateInspectOpt('ignore_images', e.target.value)}
                    />
                  </label>
                </div>
              )}

              {inspectionChecks.includes('console') && (
                <div className="tp-card">
                  <h4>{INSPECTION_GOALS.console}</h4>
                  <label className="tp-field">
                    <span className="tp-field-label">禁止出现的错误文字 <OptionalBadge /></span>
                    <textarea
                      rows={2}
                      value={inspectOpts.forbidden_errors}
                      onChange={(e) => updateInspectOpt('forbidden_errors', e.target.value)}
                    />
                  </label>
                  <label className="tp-field">
                    <span className="tp-field-label">忽略错误文字 <OptionalBadge /></span>
                    <textarea
                      rows={2}
                      value={inspectOpts.ignore_errors}
                      onChange={(e) => updateInspectOpt('ignore_errors', e.target.value)}
                    />
                  </label>
                </div>
              )}

              {inspectionChecks.includes('network') && (
                <div className="tp-card">
                  <h4>{INSPECTION_GOALS.network}</h4>
                  <label className="tp-field">
                    <span className="tp-field-label">关键接口地址包含 <OptionalBadge /></span>
                    <input
                      type="text"
                      placeholder="例如 /api/products"
                      value={inspectOpts.critical_request}
                      onChange={(e) => updateInspectOpt('critical_request', e.target.value)}
                    />
                  </label>
                  <label className="tp-checkline" style={{ marginBottom: 8 }}>
                    <input
                      type="checkbox"
                      checked={inspectOpts.require_request}
                      onChange={(e) => updateInspectOpt('require_request', e.target.checked)}
                    />
                    <span>要求关键请求必须出现</span>
                  </label>
                  <label className="tp-field">
                    <span className="tp-field-label">忽略请求地址 <OptionalBadge /></span>
                    <textarea
                      rows={2}
                      value={inspectOpts.ignore_requests}
                      onChange={(e) => updateInspectOpt('ignore_requests', e.target.value)}
                    />
                  </label>
                </div>
              )}

              {inspectionChecks.includes('responsive') && (
                <div className="tp-card">
                  <h4>{INSPECTION_GOALS.responsive}</h4>
                  <p className="tp-note">桌面 1440 × 900；手机 390 × 844。保留两份截图供复核。</p>
                  <label className="tp-field">
                    <span className="tp-field-label">忽略溢出区域 <OptionalBadge /></span>
                    <input
                      type="text"
                      placeholder="CSS 选择器，例如 .carousel"
                      value={inspectOpts.layout_ignore}
                      onChange={(e) => updateInspectOpt('layout_ignore', e.target.value)}
                    />
                  </label>
                </div>
              )}

              {inspectionChecks.includes('performance') && (
                <div className="tp-card">
                  <h4>{INSPECTION_GOALS.performance}</h4>
                  <label className="tp-field">
                    <span className="tp-field-label">测量次数 <OptionalBadge /></span>
                    <select
                      value={inspectOpts.samples}
                      onChange={(e) => updateInspectOpt('samples', e.target.value)}
                    >
                      <option value="1">单次测量</option>
                      <option value="3">三次测量（中位数）</option>
                    </select>
                  </label>
                  <label className="tp-field">
                    <span className="tp-field-label">指标 <OptionalBadge /></span>
                    <select
                      value={inspectOpts.metric}
                      onChange={(e) => updateInspectOpt('metric', e.target.value)}
                    >
                      <option value="dom_ms">DOM 就绪</option>
                      <option value="response_ms">主文档首字节</option>
                      <option value="load_ms">页面加载事件</option>
                      <option value="ready_ms">约定主体就绪</option>
                    </select>
                  </label>
                  <label className="tp-field">
                    <span className="tp-field-label">阈值（毫秒） <OptionalBadge /></span>
                    <input
                      type="number"
                      min={0}
                      placeholder="0 或留空仅供观察"
                      value={inspectOpts.threshold_ms}
                      onChange={(e) => updateInspectOpt('threshold_ms', e.target.value)}
                    />
                  </label>
                </div>
              )}

              {inspectionChecks.includes('title') && (
                <div className="tp-card">
                  <h4>{INSPECTION_GOALS.title}</h4>
                  <label className="tp-field">
                    <span className="tp-field-label">预期标题</span>
                    <input
                      type="text"
                      placeholder="选择标题检查后必填"
                      value={inspectOpts.expected_title}
                      onChange={(e) => updateInspectOpt('expected_title', e.target.value)}
                    />
                  </label>
                  <label className="tp-field">
                    <span className="tp-field-label">匹配方式 <OptionalBadge /></span>
                    <select
                      value={inspectOpts.title_mode}
                      onChange={(e) => updateInspectOpt('title_mode', e.target.value)}
                    >
                      <option value="exact">精确匹配</option>
                      <option value="contains">包含指定文字</option>
                    </select>
                  </label>
                </div>
              )}
            </div>

            <details style={{ marginTop: 12 }}>
              <summary style={{ cursor: 'pointer', fontSize: 13, color: 'var(--muted)' }}>
                高级设置 <OptionalBadge />
              </summary>
              <div className="tp-grid-2" style={{ marginTop: 10 }}>
                <label className="tp-field">
                  <span className="tp-field-label">关键区域 CSS 定位 <OptionalBadge /></span>
                  <input
                    type="text"
                    value={inspectOpts.selector}
                    onChange={(e) => updateInspectOpt('selector', e.target.value)}
                  />
                </label>
                <label className="tp-field">
                  <span className="tp-field-label">预期状态码 <OptionalBadge /></span>
                  <input
                    type="text"
                    placeholder="逗号分隔，留空按默认规则"
                    value={inspectOpts.status_codes}
                    onChange={(e) => updateInspectOpt('status_codes', e.target.value)}
                  />
                </label>
                <label className="tp-field">
                  <span className="tp-field-label">页面与内容等待（秒） <OptionalBadge /></span>
                  <input
                    type="number"
                    min={0}
                    placeholder="8"
                    value={inspectOpts.wait_seconds}
                    onChange={(e) => updateInspectOpt('wait_seconds', e.target.value)}
                  />
                </label>
                <label className="tp-field">
                  <span className="tp-field-label">异常观察（秒） <OptionalBadge /></span>
                  <input
                    type="number"
                    min={0}
                    placeholder="2"
                    value={inspectOpts.observe_seconds}
                    onChange={(e) => updateInspectOpt('observe_seconds', e.target.value)}
                  />
                </label>
                <label className="tp-field">
                  <span className="tp-field-label">最多滚动次数 <OptionalBadge /></span>
                  <input
                    type="number"
                    min={0}
                    placeholder="3"
                    value={inspectOpts.scroll_steps}
                    onChange={(e) => updateInspectOpt('scroll_steps', e.target.value)}
                  />
                </label>
              </div>
            </details>
          </section>

          <section className="tp-form-group">
            <div className="tp-form-group-head">
              <span className="tp-group-index">05</span>
              <h3>标签与任务说明 <OptionalBadge /></h3>
            </div>
            {renderTagEditor()}
            <label className="tp-field" style={{ marginTop: 10 }}>
              <span className="tp-field-label">说明 <OptionalBadge /></span>
              <input
                type="text"
                placeholder="任务说明，可选"
                value={inspectOpts.description}
                onChange={(e) => updateInspectOpt('description', e.target.value)}
              />
            </label>
          </section>
        </>
      )}

      {error && (
        <p className="tp-error-text" role="alert">
          {error}
        </p>
      )}

      <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 16 }}>
        {onCancel && (
          <button type="button" className="tp-btn" onClick={onCancel}>
            取消
          </button>
        )}
        <button type="submit" className="tp-btn primary" disabled={submitting}>
          {submitting
            ? '正在提交…'
            : onDraft ? draftSubmitLabel : taskType === 'WEB_ACCEPTANCE'
              ? '开始检查'
              : '提交任务'}
        </button>
      </div>
    </form>
  );
};
