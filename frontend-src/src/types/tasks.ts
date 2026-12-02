export type TaskType =
  | 'MOCK'
  | 'CSV_ANALYSIS'
  | 'WEB_DIGEST'
  | 'WEB_COMPARE'
  | 'REPO_CHECK'
  | 'WEB_ACCEPTANCE';

export type TaskStatus =
  | 'PENDING'
  | 'RUNNING'
  | 'SUCCESS'
  | 'FAILED'
  | 'TIMEOUT'
  | 'CANCELLED';

export type StepStatus = 'RUNNING' | 'SUCCESS' | 'FAILED';

export interface TaskStep {
  id: string;
  task_id: string;
  step_index: number;
  name: string;
  status: StepStatus;
  output: string | null;
  error_code: string | null;
  error_message: string | null;
  duration_ms: number | null;
  started_at: string;
  finished_at: string | null;
}

export interface Artifact {
  sha256?: string;
  role?: string;
  title?: string;
  id: string;
  task_id: string;
  filename: string;
  relative_path: string;
  content_type: string;
  size_bytes: number;
  created_at: string;
}

export interface TaskRecord {
  id: string;
  task_type: TaskType;
  status: TaskStatus;
  params: Record<string, unknown>;
  result: Record<string, unknown> | null;
  error_code: string | null;
  error_message: string | null;
  attempt: number;
  retry_of: string | null;
  owner_id: string | null;
  dedupe_key: string | null;
  tags: string[];
  deduplicated: boolean;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  steps: TaskStep[];
  artifacts: Artifact[];
}

export interface CreateTaskRequest {
  task_type: TaskType;
  params: Record<string, unknown>;
}

export interface TaskListParams {
  q?: string;
  status?: string;
  task_type?: string;
  page?: number;
  page_size?: number;
}

export interface TaskListResponse {
  items: TaskRecord[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
  counts: Record<string, number>;
}

export interface BatchCreateRequest {
  task_type: TaskType;
  targets: string[];
  batch_name?: string;
  inspection_params?: Record<string, unknown>;
}

export interface BatchCreateItem {
  target: string;
  task_id: string | null;
  deduplicated: boolean;
  error: string | null;
}

export interface BatchCreateResponse {
  batch_id: string;
  batch_name: string;
  created: number;
  deduplicated: number;
  items: BatchCreateItem[];
}

export interface BatchDeleteRequest {
  task_ids: string[];
}

export interface BatchDeleteResponse {
  deleted: number;
  skipped: string[];
}

export interface CleanupRequest {
  statuses?: TaskStatus[];
  older_than_days?: number;
}

export interface ArtifactPreviewResponse {
  sha256?: string;
  id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  kind: 'image' | 'text' | 'binary' | string;
  text: string | null;
  truncated: boolean;
  url: string;
}

export interface TaskChatMessage {
  id: string;
  task_id: string;
  role: 'user' | 'assistant' | string;
  content: string;
  created_at: string;
}

export interface TaskChatResponse {
  messages: TaskChatMessage[];
  reply: TaskChatMessage | null;
  available: boolean;
  degraded_reason: string | null;
}

export interface TaskSnapshotItem {
  name: string;
  size: number;
  url: string;
}

export interface TaskSnapshotsResponse {
  items: TaskSnapshotItem[];
  message?: string;
}
