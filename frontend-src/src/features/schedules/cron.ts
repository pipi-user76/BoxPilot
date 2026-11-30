export type CronMode = 'minutes' | 'hourly' | 'daily' | 'weekly' | 'custom';

export interface CronBuilderState {
  mode: CronMode;
  everyMinutes: number;
  minute: number;
  hour: number;
  weekday: number;
  customCron: string;
}

const WEEKDAY_NAMES: Record<string, string> = {
  '0': '周日',
  '1': '周一',
  '2': '周二',
  '3': '周三',
  '4': '周四',
  '5': '周五',
  '6': '周六',
  '7': '周日',
};

const FIELD_BOUNDS: Array<[string, number, number]> = [
  ['分钟', 0, 59],
  ['小时', 0, 23],
  ['日期', 1, 31],
  ['月份', 1, 12],
  ['星期', 0, 7],
];

function isValidCronAtom(token: string, min: number, max: number): boolean {
  if (!token) return false;
  const parts = token.split(',');
  for (const part of parts) {
    const [rangePart, stepPart, ...extra] = part.split('/');
    if (extra.length > 0) return false;
    if (stepPart !== undefined) {
      if (!/^\d+$/.test(stepPart)) return false;
      const step = Number(stepPart);
      if (step < 1 || step > max - min + 1) return false;
    }
    if (rangePart === '*') continue;
    if (rangePart.includes('-')) {
      const [startStr, endStr, ...rest] = rangePart.split('-');
      if (rest.length > 0 || !/^\d+$/.test(startStr) || !/^\d+$/.test(endStr)) return false;
      const start = Number(startStr);
      const end = Number(endStr);
      if (start < min || end > max || start > end) return false;
    } else {
      if (!/^\d+$/.test(rangePart)) return false;
      const num = Number(rangePart);
      if (num < min || num > max) return false;
    }
  }
  return true;
}

export function validateCron(expr: string): string | null {
  const trimmed = expr.trim();
  if (!trimmed) return 'Cron 表达式不能为空';
  const parts = trimmed.split(/\s+/);
  if (parts.length !== 5) {
    return 'Cron 表达式必须是 5 段格式（分 时 日 月 周），例如：0 9 * * *';
  }
  for (let i = 0; i < 5; i += 1) {
    const [label, min, max] = FIELD_BOUNDS[i];
    if (!isValidCronAtom(parts[i], min, max)) {
      return `Cron ${label}字段「${parts[i]}」无效（范围 ${min}-${max}）`;
    }
  }
  return null;
}

export function formatCronRule(cron: string): string {
  const parts = cron.trim().split(/\s+/);
  if (parts.length !== 5) return cron;
  const [minute, hour, day, month, week] = parts;
  if (minute.startsWith('*/') && hour === '*' && day === '*' && month === '*' && week === '*') {
    return `每 ${minute.slice(2)} 分钟`;
  }
  if (/^\d+$/.test(minute) && hour === '*' && day === '*' && month === '*' && week === '*') {
    return `每小时第 ${Number(minute)} 分`;
  }
  if (/^\d+$/.test(minute) && /^\d+$/.test(hour) && day === '*' && month === '*' && week === '*') {
    return `每天 ${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
  }
  if (/^\d+$/.test(minute) && /^\d+$/.test(hour) && day === '*' && month === '*' && WEEKDAY_NAMES[week]) {
    return `每${WEEKDAY_NAMES[week]} ${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
  }
  return cron;
}

export function buildCronFromBuilder(state: CronBuilderState): string {
  if (state.mode === 'custom') {
    return state.customCron.trim();
  }
  const minute = Math.min(Math.max(Math.trunc(state.minute || 0), 0), 59);
  const hour = Math.min(Math.max(Math.trunc(state.hour || 0), 0), 23);
  const every = Math.min(Math.max(Math.trunc(state.everyMinutes || 30), 1), 59);
  const weekday = Math.min(Math.max(Math.trunc(state.weekday || 0), 0), 6);

  if (state.mode === 'minutes') return `*/${every} * * * *`;
  if (state.mode === 'hourly') return `${minute} * * * *`;
  if (state.mode === 'weekly') return `${minute} ${hour} * * ${weekday}`;
  return `${minute} ${hour} * * *`;
}

export function parseCronToBuilder(cron: string): CronBuilderState {
  const base: CronBuilderState = {
    mode: 'daily',
    everyMinutes: 30,
    minute: 0,
    hour: 8,
    weekday: 1,
    customCron: cron.trim() || '0 8 * * *',
  };
  const parts = cron.trim().split(/\s+/);
  if (parts.length !== 5) {
    return { ...base, mode: 'custom', customCron: cron.trim() };
  }
  const [minute, hour, day, month, week] = parts;
  if (minute.startsWith('*/') && /^\d+$/.test(minute.slice(2)) && hour === '*' && day === '*' && month === '*' && week === '*') {
    return { ...base, mode: 'minutes', everyMinutes: Number(minute.slice(2)) };
  }
  if (/^\d+$/.test(minute) && hour === '*' && day === '*' && month === '*' && week === '*') {
    return { ...base, mode: 'hourly', minute: Number(minute) };
  }
  if (/^\d+$/.test(minute) && /^\d+$/.test(hour) && day === '*' && month === '*' && week === '*') {
    return { ...base, mode: 'daily', hour: Number(hour), minute: Number(minute) };
  }
  if (/^\d+$/.test(minute) && /^\d+$/.test(hour) && day === '*' && month === '*' && /^[0-6]$/.test(week)) {
    return { ...base, mode: 'weekly', hour: Number(hour), minute: Number(minute), weekday: Number(week) };
  }
  return { ...base, mode: 'custom', customCron: cron.trim() };
}
