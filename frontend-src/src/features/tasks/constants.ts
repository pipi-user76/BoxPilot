import type { TaskRecord, TaskStatus, TaskType } from '../../types';

export const TASK_TYPE_LABELS: Record<string, string> = {
  MOCK: '开发验证',
  CSV_ANALYSIS: 'CSV 数据分析',
  WEB_DIGEST: '网页资料整理',
  WEB_COMPARE: '网页对比',
  REPO_CHECK: '代码仓库体检',
  WEB_ACCEPTANCE: '网页检查与验收',
};

export const TYPE_SHORT_LABELS: Record<string, string> = {
  WEB_DIGEST: '网页整理',
  WEB_COMPARE: '网页对比',
  CSV_ANALYSIS: 'CSV 分析',
  REPO_CHECK: '仓库体检',
  WEB_ACCEPTANCE: '网页验收',
  MOCK: '开发验证',
};

export const STATUS_LABELS: Record<string, string> = {
  PENDING: '等待中',
  RUNNING: '运行中',
  SUCCESS: '成功',
  FAILED: '失败',
  TIMEOUT: '超时',
  CANCELLED: '已取消',
};

export const RETRYABLE_STATUSES = new Set<TaskStatus>(['FAILED', 'TIMEOUT', 'CANCELLED']);

export const STEP_DISPLAY_NAMES: Record<string, string> = {
  prepare_workspace: '准备任务目录',
  sandbox_echo: '执行沙箱验证',
  archive_result: '归档验证结果',
  validate_acceptance_input: '校验验收参数',
  open_target_page: '打开目标页面',
  capture_acceptance_screenshot: '截取整页截图',
  write_acceptance_report: '生成验收报告',
  validate_web_url: '校验网页地址',
  open_web_page: '打开网页',
  save_page_text: '提取正文并去噪',
  extract_article: '提取正文并去噪',
  capture_page_screenshot: '截取整页截图',
  write_web_digest_report: '生成整理报告',
  validate_csv_upload: '校验 CSV 文件',
  upload_csv_to_sandbox: '上传分析文件',
  run_csv_analyzer: '执行数据分析',
  save_csv_summary: '生成分析报告',
  validate_repository: '校验仓库地址',
  clone_repository: '获取仓库代码',
  detect_toolchain: '识别项目类型',
  run_repository_tests: '运行项目测试',
  write_check_report: '生成检查报告',
};

export interface FeatureMeta {
  title: string;
  note: string;
  createLabel: string;
}

export const FEATURE_TYPES: TaskType[] = [
  'WEB_DIGEST',
  'WEB_COMPARE',
  'CSV_ANALYSIS',
  'REPO_CHECK',
  'WEB_ACCEPTANCE',
];

export const FEATURE_META: Record<string, FeatureMeta> = {
  WEB_DIGEST: {
    title: '网页资料整理',
    note: '抓取正文与截图，并按阅读目标做精读。',
    createLabel: '新建网页资料整理任务',
  },
  WEB_COMPARE: {
    title: '网页对比',
    note: '抓取 2 到 10 个网页，按维度生成对比表并标出冲突。',
    createLabel: '新建网页对比任务',
  },
  CSV_ANALYSIS: {
    title: 'CSV 数据分析',
    note: '上传 CSV，生成列概览、缺失值和完整度报告。',
    createLabel: '新建 CSV 数据分析任务',
  },
  REPO_CHECK: {
    title: '代码仓库体检',
    note: '克隆仓库，准备独立环境并运行仓库自带的测试。',
    createLabel: '新建代码仓库体检任务',
  },
  WEB_ACCEPTANCE: {
    title: '网页检查与验收',
    note: '按所选目标检查页面、资源、布局与耗时，保留问题证据。',
    createLabel: '新建网页检查与验收任务',
  },
};

export const INSPECTION_GOALS: Record<string, string> = {
  navigation: '页面状态与最终地址',
  content: '主体内容展示',
  images: '图片加载',
  console: '浏览器脚本异常',
  network: '关键资源与接口',
  responsive: '桌面与手机展示',
  performance: '加载耗时',
  title: '页面标题检查',
};

export const INSPECTION_VERDICT_LABELS: Record<string, string> = {
  PASS: '通过',
  FAIL: '未通过',
  WARN: '需关注',
  ERROR: '未完成',
  NA: '不适用',
};

export const CSV_TABLE_KINDS: Record<string, string> = {
  numeric_timeseries: '数值时序表',
  cross_matrix: '二维交叉表',
  numeric_snapshot: '数值快照表',
  compare_checklist: '分类对比清单',
  text_archive: '纯文本归档',
  mixed: '混合表',
  multi_dataset: '多数据集',
};

export const PRESET_COMPARE_DIMENSIONS = ['适用场景', '优缺点', '性能', '限制', '版本'];
export const PRESET_TAGS = ['生活', '学习', '工作'];

export const READING_GOALS: Array<[string, string]> = [
  ['', '不设目标（保留正文整理）'],
  ['notes', '学习笔记'],
  ['steps', '步骤教程'],
  ['compare', '优缺点对比'],
  ['specs', '参数清单'],
  ['risks', '风险局限整理'],
  ['custom', '自定义目标…'],
];

const HOSTLIKE = /https?:\/\/|www\.|\b[\w-]+\.(?:com|cn|org|net|io|dev|edu|gov)\b/i;

export function formatTime(value: string | null | undefined): string {
  if (!value) return '-';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false });
}

export function formatShortTime(value: string | null | undefined): string {
  if (!value) return '-';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function formatSize(bytes: number | null | undefined): string {
  if (!bytes) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function shortId(taskId: string): string {
  return `#${taskId.slice(0, 8)}`;
}

export function cleanTitle(value: unknown, limit = 24): string {
  return String(value || '')
    .split('|')[0]
    .split('—')[0]
    .trim()
    .slice(0, limit);
}

export function getTaskSummary(task: TaskRecord): Record<string, unknown> {
  const result = task.result;
  if (result && typeof result === 'object' && result.summary && typeof result.summary === 'object') {
    return result.summary as Record<string, unknown>;
  }
  return {};
}

export function targetLabel(task: TaskRecord): string {
  const params = task.params || {};
  const summary = getTaskSummary(task);

  if (task.task_type === 'WEB_DIGEST') {
    const label = String(summary.label || '').trim();
    if (label && !HOSTLIKE.test(label) && !/未找到|找不到|404|not found|page not found|访问失败/i.test(label)) {
      return label.slice(0, 24);
    }
    const title = cleanTitle(summary.title);
    return title && !HOSTLIKE.test(title) ? title : '网页资料整理';
  }
  if (task.task_type === 'WEB_ACCEPTANCE') {
    const raw = String(params.url || '');
    try {
      return new URL(raw.includes('//') ? raw : `https://${raw}`).host || raw;
    } catch {
      return raw || '网页';
    }
  }
  if (task.task_type === 'REPO_CHECK') {
    const repo = String(params.repo_url || '').replace(/\/+$/, '');
    if (repo === 'demo://python') return 'demo://python';
    return repo.split('/').pop()?.replace(/\.git$/, '') || '代码仓库';
  }
  if (task.task_type === 'CSV_ANALYSIS') {
    const sources = Array.isArray(params.sources)
      ? (params.sources as Array<{ name?: unknown }>)
      : [];
    const firstSourceName = sources[0]?.name ? String(sources[0].name).trim() : '';
    return String(params.source_filename || params.filename || firstSourceName || '数据文件');
  }
  if (task.task_type === 'WEB_COMPARE') {
    const label = String(summary.label || '').trim();
    if (label && !HOSTLIKE.test(label)) return label.slice(0, 24);
    const sources = Array.isArray(summary.sources) ? summary.sources : [];
    const titles = sources
      .map((source) => cleanTitle((source as Record<string, unknown>)?.title))
      .filter(
        (title) =>
          title && !HOSTLIKE.test(title) && !/未找到|找不到|404|not found|page not found|访问失败/i.test(title),
      );
    if (titles.length === 2) return `${titles[0].slice(0, 16)} vs ${titles[1].slice(0, 16)}`;
    if (titles.length > 2) return `${titles[0].slice(0, 12)} / ${titles[1].slice(0, 12)} 等 ${titles.length} 站`;
    if (titles.length === 1) return titles[0].slice(0, 24);
    return '网页对比';
  }
  return '任务';
}

export function batchName(task: TaskRecord): string {
  return String(task.params?._batch_name || '').trim();
}

export function tagColor(text: string): number {
  let hash = 0;
  for (const ch of String(text || '')) {
    hash = (hash * 31 + (ch.codePointAt(0) ?? 0)) % 8;
  }
  return hash;
}

export function artifactIcon(filename: string): string {
  const ext = String(filename).split('.').pop()?.toLowerCase() || '';
  if (['png', 'jpg', 'jpeg', 'webp'].includes(ext)) return 'IMG';
  if (ext === 'json') return '{}';
  if (['md', 'txt', 'log', 'csv'].includes(ext)) return 'TXT';
  return 'FILE';
}

export function executionStatusLabel(task: TaskRecord): string {
  // 执行状态与检查结论分离：WEB_ACCEPTANCE 执行完成不等于验收通过
  if (task.task_type === 'WEB_ACCEPTANCE' && task.status === 'SUCCESS') {
    return '执行完成';
  }
  return STATUS_LABELS[task.status] || task.status;
}

export function getRowTitle(task: TaskRecord, pageType: string): string {
  const summary = getTaskSummary(task);
  const typeLabel = TASK_TYPE_LABELS[task.task_type] || task.task_type;
  const datasets = Array.isArray(summary.datasets) ? summary.datasets : [];
  const target =
    task.task_type === 'CSV_ANALYSIS' && datasets.length > 1
      ? `${datasets.length} 个数据集`
      : targetLabel(task);

  if (task.task_type === 'CSV_ANALYSIS' && datasets.length > 1) {
    return `${typeLabel} · ${target}`;
  }
  if (target === typeLabel) return typeLabel;
  if (pageType === task.task_type) return target;
  return `${typeLabel} · ${target}`;
}
