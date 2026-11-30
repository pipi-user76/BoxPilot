import type { TaskType } from './tasks';

export interface NotificationRecord {
  id: string;
  user_id: string;
  task_id: string;
  task_type: TaskType;
  kind: 'success' | 'error' | string;
  title: string;
  body: string;
  created_at: string;
  read_at: string | null;
}

export interface NotificationList {
  items: NotificationRecord[];
  unread: number;
}

export interface TagRecord {
  id: string;
  owner_id: string;
  name: string;
  created_at: string;
}

export interface AnnotationRecord {
  id: string;
  owner_id: string;
  task_id: string | null;
  document_id: string | null;
  artifact_name: string;
  block_index: number;
  start_offset: number;
  end_offset: number;
  quote: string;
  note: string;
  created_at: string;
}

export interface AnnotationCreate {
  artifact_name?: string;
  block_index?: number;
  start_offset: number;
  end_offset: number;
  quote: string;
  note?: string;
}

export interface HealthResponse {
  status: string;
  app: string;
  sandbox: Record<string, unknown>;
  store: string;
}
