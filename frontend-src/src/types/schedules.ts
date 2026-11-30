import type { TaskType } from './tasks';

export interface ScheduleCreate {
  task_type: TaskType;
  params: Record<string, unknown>;
  cron: string;
  name?: string;
}

export interface ScheduleUpdate {
  enabled: boolean;
}

export interface ScheduleRecord {
  id: string;
  name: string;
  task_type: TaskType;
  params: Record<string, unknown>;
  cron: string;
  enabled: boolean;
  owner_id: string | null;
  next_run_at: string;
  last_run_at: string | null;
  last_task_id: string | null;
  created_at: string;
}
