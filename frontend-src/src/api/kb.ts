import { apiRequest } from './client';
import type {
  KbAnswer,
  KbAskRequest,
  KbConversationSummary,
  KbDocumentCreate,
  KbDocumentRecord,
  KbDocumentSummary,
  KbMessageRecord,
  KbTaskIngestRequest,
  KnowledgeBaseCreate,
  KnowledgeBaseRecord,
  KbLinkedWorkspacesResponse,
  KbRecommendation,
  TaskKbDocument,
  WorkspaceRecord,
} from '../types';

export const kbApi = {
  list: () => apiRequest<KnowledgeBaseRecord[]>('/kb'),
  getDefaults: () => apiRequest<{ kb_ids: string[] }>('/kb/defaults'),
  setDefaults: (kbIds: string[]) =>
    apiRequest<{ kb_ids: string[] }>('/kb/defaults', {
      method: 'PUT',
      body: { kb_ids: kbIds },
    }),
  recommend: (q: string, limit = 3) =>
    apiRequest<KbRecommendation[]>('/kb/recommend', { query: { q, limit } }),
  create: (payload: KnowledgeBaseCreate) =>
    apiRequest<KnowledgeBaseRecord>('/kb', { method: 'POST', body: payload }),
  rename: (kbId: string, name: string) =>
    apiRequest<KnowledgeBaseRecord>(`/kb/${encodeURIComponent(kbId)}`, {
      method: 'PATCH',
      body: { name },
    }),
  delete: (kbId: string) =>
    apiRequest<void>(`/kb/${encodeURIComponent(kbId)}`, { method: 'DELETE' }),
  listDocuments: (kbId: string) =>
    apiRequest<KbDocumentSummary[]>(`/kb/${encodeURIComponent(kbId)}/documents`),
  listTaskDocuments: (taskId: string) =>
    apiRequest<TaskKbDocument[]>(`/tasks/${encodeURIComponent(taskId)}/kb-documents`),
  addDocument: (kbId: string, payload: KbDocumentCreate) =>
    apiRequest<KbDocumentRecord>(`/kb/${encodeURIComponent(kbId)}/documents`, {
      method: 'POST',
      body: payload,
    }),
  addDocumentsBatch: (kbId: string, taskIds: string[]) =>
    apiRequest<KbDocumentRecord[]>(`/kb/${encodeURIComponent(kbId)}/documents/batch`, {
      method: 'POST',
      body: { task_ids: taskIds },
    }),
  ingestTask: (kbId: string, payload: KbTaskIngestRequest) =>
    apiRequest<KbDocumentRecord[]>(`/kb/${encodeURIComponent(kbId)}/ingest-task`, {
      method: 'POST',
      body: payload,
    }),
  deleteDocument: (kbId: string, documentId: string) =>
    apiRequest<void>(
      `/kb/${encodeURIComponent(kbId)}/documents/${encodeURIComponent(documentId)}`,
      { method: 'DELETE' },
    ),
  refreshDocument: (kbId: string, documentId: string) =>
    apiRequest<KbDocumentRecord>(
      `/kb/${encodeURIComponent(kbId)}/documents/${encodeURIComponent(documentId)}/refresh`,
      { method: 'POST' },
    ),
  uploadDocument: (kbId: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return apiRequest<KbDocumentRecord>(`/kb/${encodeURIComponent(kbId)}/upload`, {
      method: 'POST',
      body: form,
    });
  },
  ask: (kbId: string, payload: KbAskRequest) =>
    apiRequest<KbAnswer>(`/kb/${encodeURIComponent(kbId)}/ask`, {
      method: 'POST',
      body: payload,
    }),
  askStreamUrl: (kbId: string) => `/kb/${encodeURIComponent(kbId)}/ask/stream`,
  listConversations: (kbId: string, limit = 50) =>
    apiRequest<KbConversationSummary[]>(`/kb/${encodeURIComponent(kbId)}/conversations`, {
      query: { limit },
    }),
  renameConversation: (kbId: string, conversationId: string, title: string) =>
    apiRequest<{ ok: boolean }>(
      `/kb/${encodeURIComponent(kbId)}/conversations/${encodeURIComponent(conversationId)}`,
      { method: 'PATCH', body: { title } },
    ),
  deleteConversation: (kbId: string, conversationId: string) =>
    apiRequest<{ ok: boolean }>(
      `/kb/${encodeURIComponent(kbId)}/conversations/${encodeURIComponent(conversationId)}`,
      { method: 'DELETE' },
    ),
  listMessages: (kbId: string, conversationId?: string, limit = 50) =>
    apiRequest<KbMessageRecord[]>(`/kb/${encodeURIComponent(kbId)}/messages`, {
      query: { conversation_id: conversationId, limit },
    }),
  linkedWorkspaces: (kbId: string) =>
    apiRequest<KbLinkedWorkspacesResponse>(`/kb/${encodeURIComponent(kbId)}/linked-workspaces`),
  openWorkspace: (kbId: string) =>
    apiRequest<WorkspaceRecord>(`/kb/${encodeURIComponent(kbId)}/open-workspace`, {
      method: 'POST',
    }),
};
