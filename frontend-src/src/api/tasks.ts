import { apiRequest, buildUrl } from './client';
import type {
  Artifact,
  ArtifactPreviewResponse,
  BatchCreateRequest,
  BatchCreateResponse,
  BatchDeleteRequest,
  BatchDeleteResponse,
  CleanupRequest,
  CreateTaskRequest,
  TaskChatResponse,
  TaskListParams,
  TaskListResponse,
  TaskRecord,
  TaskSnapshotsResponse,
} from '../types';

export const tasksApi = {
  list: (params?: TaskListParams) =>
    apiRequest<TaskListResponse>('/tasks', {
      query: params
        ? {
            q: params.q,
            status: params.status,
            task_type: params.task_type,
            page: params.page,
            page_size: params.page_size,
          }
        : undefined,
    }),
  get: (taskId: string) => apiRequest<TaskRecord>(`/tasks/${encodeURIComponent(taskId)}`),
  create: (payload: CreateTaskRequest) =>
    apiRequest<TaskRecord>('/tasks', { method: 'POST', body: payload }),
  createBatch: (payload: BatchCreateRequest) =>
    apiRequest<BatchCreateResponse>('/tasks/batch', { method: 'POST', body: payload }),
  createCsv: (files: File[]) => {
    const form = new FormData();
    for (const file of files) {
      form.append('files', file);
    }
    return apiRequest<TaskRecord>('/tasks/csv', { method: 'POST', body: form });
  },
  cancel: (taskId: string) =>
    apiRequest<TaskRecord>(`/tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' }),
  retry: (taskId: string) =>
    apiRequest<TaskRecord>(`/tasks/${encodeURIComponent(taskId)}/retry`, { method: 'POST' }),
  batchDelete: (payload: BatchDeleteRequest) =>
    apiRequest<BatchDeleteResponse>('/tasks/batch-delete', { method: 'POST', body: payload }),
  cleanup: (payload: CleanupRequest) =>
    apiRequest<BatchDeleteResponse>('/tasks/cleanup', { method: 'POST', body: payload }),
  listArtifacts: (taskId: string) =>
    apiRequest<Artifact[]>(`/tasks/${encodeURIComponent(taskId)}/artifacts`),
  previewArtifact: (artifactId: string) =>
    apiRequest<ArtifactPreviewResponse>(`/artifacts/${encodeURIComponent(artifactId)}/preview`),
  artifactDownloadUrl: (artifactId: string, inline = false) =>
    buildUrl(`/artifacts/${encodeURIComponent(artifactId)}/download`, inline ? { inline: 1 } : undefined),
  taskArchiveUrl: (taskId: string) => `/tasks/${encodeURIComponent(taskId)}/artifacts/archive`,
  batchArchiveUrl: (taskIds: string[]) =>
    buildUrl('/tasks/artifacts/archive', { task_ids: taskIds.join(',') }),
  getChat: (taskId: string) =>
    apiRequest<TaskChatResponse>(`/tasks/${encodeURIComponent(taskId)}/chat`),
  sendChat: (taskId: string, question: string) =>
    apiRequest<TaskChatResponse>(`/tasks/${encodeURIComponent(taskId)}/chat`, {
      method: 'POST',
      body: { question },
    }),
  listSnapshots: (taskId: string) =>
    apiRequest<TaskSnapshotsResponse>(`/tasks/${encodeURIComponent(taskId)}/snapshots`),
  exportUrl: (taskId: string, format: 'md' | 'csv' | 'gb7714' = 'md') =>
    buildUrl(`/tasks/${encodeURIComponent(taskId)}/export`, { format }),
};
