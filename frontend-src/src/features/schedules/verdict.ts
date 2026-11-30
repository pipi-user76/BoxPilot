import type { TaskRecord } from '../../types';

export type InspectionVerdict = 'PASS' | 'FAIL' | 'WARN' | 'ERROR' | 'NA';

export interface StatusDisplay {
  execTone: 'success' | 'running' | 'danger' | 'neutral';
  execLabel: string;
  verdict: InspectionVerdict | null;
  verdictTone: 'success' | 'warn' | 'danger' | 'neutral' | null;
  verdictLabel: string | null;
}

const VALID_VERDICTS = new Set<string>(['PASS', 'FAIL', 'WARN', 'ERROR', 'NA']);

const VERDICT_META: Record<
  InspectionVerdict,
  { tone: 'success' | 'warn' | 'danger' | 'neutral'; label: string }
> = {
  PASS: { tone: 'success', label: '通过' },
  FAIL: { tone: 'danger', label: '未通过' },
  WARN: { tone: 'warn', label: '需关注' },
  ERROR: { tone: 'danger', label: '未完成' },
  NA: { tone: 'neutral', label: '不适用' },
};

export function extractInspectionVerdict(task: TaskRecord): InspectionVerdict | null {
  if (task.task_type !== 'WEB_ACCEPTANCE') return null;
  const result = task.result;
  if (!result || typeof result !== 'object') return null;
  const summary =
    result.summary && typeof result.summary === 'object'
      ? (result.summary as Record<string, unknown>)
      : null;
  if (!summary) return null;

  const overall = String(summary.overall ?? '').toUpperCase();
  if (VALID_VERDICTS.has(overall)) {
    return overall as InspectionVerdict;
  }
  if (typeof summary.passed === 'boolean') {
    return summary.passed ? 'PASS' : 'FAIL';
  }
  return null;
}

export function getRunStatusDisplay(task: TaskRecord): StatusDisplay {
  const verdict = extractInspectionVerdict(task);
  const verdictMeta = verdict ? VERDICT_META[verdict] : null;

  if (task.status === 'SUCCESS') {
    // 核心红线：执行状态与检查结论分离，WEB_ACCEPTANCE 执行完成不等于验收通过
    if (task.task_type === 'WEB_ACCEPTANCE') {
      return {
        execTone: 'neutral',
        execLabel: '执行完成',
        verdict,
        verdictTone: verdictMeta?.tone ?? null,
        verdictLabel: verdictMeta?.label ?? null,
      };
    }
    return {
      execTone: 'success',
      execLabel: '成功',
      verdict: null,
      verdictTone: null,
      verdictLabel: null,
    };
  }

  if (task.status === 'RUNNING') {
    return {
      execTone: 'running',
      execLabel: '运行中',
      verdict: null,
      verdictTone: null,
      verdictLabel: null,
    };
  }

  if (task.status === 'PENDING') {
    return {
      execTone: 'running',
      execLabel: '排队中',
      verdict: null,
      verdictTone: null,
      verdictLabel: null,
    };
  }

  if (task.status === 'TIMEOUT') {
    return {
      execTone: 'danger',
      execLabel: '超时',
      verdict,
      verdictTone: verdictMeta?.tone ?? null,
      verdictLabel: verdictMeta?.label ?? null,
    };
  }

  if (task.status === 'CANCELLED') {
    return {
      execTone: 'neutral',
      execLabel: '已取消',
      verdict: null,
      verdictTone: null,
      verdictLabel: null,
    };
  }

  return {
    execTone: 'danger',
    execLabel: '失败',
    verdict,
    verdictTone: verdictMeta?.tone ?? null,
    verdictLabel: verdictMeta?.label ?? null,
  };
}
