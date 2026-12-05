import type {
  AgentArtifactRecord,
  AgentRunCreatePayload,
  AgentRunRecord,
  ArchiveProposalRecord,
  SkillMetaRecord,
  WorkspaceFolderRecord,
  WorkspaceKnowledgeSettings,
  WorkspaceMemoryRecord,
  WorkspaceRecord,
  WorkspaceResourceRecord,
  WorkspaceRunCheckpointRecord,
  WorkspaceWikiPageRecord,
} from '../types';
import { apiRequest, triggerUnauthorized } from './client';

export interface WorkspaceStreamEvent {
  event: string;
  data: Record<string, unknown>;
}

export const workspaceApi = {
  list: () => apiRequest<WorkspaceRecord[]>('/workspaces', { query: { create_default: false } }),

  create: (name: string, description = '', initialPrompt = '') =>
    apiRequest<WorkspaceRecord>('/workspaces', {
      method: 'POST',
      body: initialPrompt
        ? { name, description, initial_prompt: initialPrompt }
        : { name, description },
    }),

  update: (workspaceId: string, payload: { name?: string; folder_id?: string | null }) =>
    apiRequest<WorkspaceRecord>(`/workspaces/${workspaceId}`, {
      method: 'PATCH',
      body: payload,
    }),

  autoTitle: (workspaceId: string, prompt: string) =>
    apiRequest<WorkspaceRecord>(`/workspaces/${workspaceId}/auto-title`, {
      method: 'POST',
      body: { prompt },
    }),

  delete: (workspaceId: string) =>
    apiRequest<void>(`/workspaces/${workspaceId}`, { method: 'DELETE' }),

  listFolders: () => apiRequest<WorkspaceFolderRecord[]>('/workspace-folders'),

  createFolder: (name: string, workspaceIds: string[] = []) =>
    apiRequest<WorkspaceFolderRecord>('/workspace-folders', {
      method: 'POST',
      body: { name, workspace_ids: workspaceIds },
    }),

  renameFolder: (folderId: string, name: string) =>
    apiRequest<WorkspaceFolderRecord>(`/workspace-folders/${folderId}`, {
      method: 'PATCH',
      body: { name },
    }),

  deleteFolder: (folderId: string) =>
    apiRequest<void>(`/workspace-folders/${folderId}`, { method: 'DELETE' }),

  listResources: (workspaceId: string) =>
    apiRequest<WorkspaceResourceRecord[]>(`/workspaces/${workspaceId}/resources`),

  uploadResource: (workspaceId: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return apiRequest<WorkspaceResourceRecord>(`/workspaces/${workspaceId}/resources/upload`, {
      method: 'POST',
      body: form,
    });
  },

  importFromTask: (workspaceId: string, taskId: string, includeChat = true) =>
    apiRequest<WorkspaceResourceRecord>(`/workspaces/${workspaceId}/resources/from-task`, {
      method: 'POST',
      body: { task_id: taskId, include_chat: includeChat },
    }),

  openFromTask: (taskId: string) =>
    apiRequest<{ workspace_id: string; created: boolean }>('/workspaces/from-task', {
      method: 'POST',
      body: { task_id: taskId, include_chat: false },
    }),

  deleteResource: (workspaceId: string, resourceId: string) =>
    apiRequest<void>(`/workspaces/${workspaceId}/resources/${resourceId}`, { method: 'DELETE' }),

  previewResourceFile: (workspaceId: string, resourceId: string, filename: string) =>
    apiRequest<{
      resource_id: string;
      filename: string;
      kind: string;
      size_bytes: number;
      truncated?: boolean;
      content: string;
    }>(`/workspaces/${workspaceId}/resources/${resourceId}/preview`, {
      query: { filename },
    }),

  getMemory: (workspaceId: string) =>
    apiRequest<WorkspaceMemoryRecord>(`/workspaces/${workspaceId}/memory`),

  updateMemory: (workspaceId: string, content: string) =>
    apiRequest<WorkspaceMemoryRecord>(`/workspaces/${workspaceId}/memory`, {
      method: 'PUT',
      body: { content },
    }),

  listWiki: (workspaceId: string) =>
    apiRequest<WorkspaceWikiPageRecord[]>(`/workspaces/${workspaceId}/wiki`),

  saveWiki: (workspaceId: string, slug: string, content: string, title?: string, expectedRevision?: string) =>
    apiRequest<WorkspaceWikiPageRecord>(`/workspaces/${workspaceId}/wiki/${encodeURIComponent(slug)}`, {
      method: 'PUT',
      body: { content, title, expected_revision: expectedRevision },
    }),

  deleteWiki: (workspaceId: string, slug: string) =>
    apiRequest<{ deleted: boolean; slug: string }>(
      `/workspaces/${workspaceId}/wiki/${encodeURIComponent(slug)}`,
      { method: 'DELETE' },
    ),

  generateWiki: (
    workspaceId: string,
    payload: { slug?: string; topic?: string; resource_ids?: string[] | null; draft_only?: boolean } = {},
  ) =>
    apiRequest<WorkspaceWikiPageRecord>(`/workspaces/${workspaceId}/wiki/generate`, {
      method: 'POST',
      body: { draft_only: payload.draft_only ?? false, slug: payload.slug || 'overview', topic: payload.topic || '', resource_ids: payload.resource_ids ?? null },
    }),

  getRunCheckpoint: (workspaceId: string, runId: string) =>
    apiRequest<WorkspaceRunCheckpointRecord>(`/workspaces/${workspaceId}/runs/${runId}/checkpoint`),

  resumeRun: (
    workspaceId: string,
    runId: string,
    modelTier = 'auto',
    signal?: AbortSignal,
  ) =>
    apiRequest<AgentRunRecord>(`/workspaces/${workspaceId}/runs/${runId}/resume`, {
      method: 'POST',
      query: { model_tier: modelTier },
      signal,
    }),

  listSkills: (workspaceId: string) =>
    apiRequest<SkillMetaRecord[]>(`/workspaces/${workspaceId}/skills`),

  listRuns: (workspaceId: string, conversationId?: string) =>
    apiRequest<AgentRunRecord[]>(`/workspaces/${workspaceId}/runs`, {
      query: conversationId ? { conversation_id: conversationId } : undefined,
    }),

  cancelRun: (workspaceId: string, runId: string) =>
    apiRequest<{ cancelled: boolean; run_id: string }>(
      `/workspaces/${workspaceId}/runs/${runId}/cancel`,
      { method: 'POST' },
    ),

  listArtifacts: (workspaceId: string) =>
    apiRequest<AgentArtifactRecord[]>(`/workspaces/${workspaceId}/artifacts`),

  setArtifactPinned: (workspaceId: string, artifactId: string, pinned: boolean) =>
    apiRequest<AgentArtifactRecord>(`/workspaces/${workspaceId}/artifacts/${artifactId}/pin`, {
      method: 'PATCH',
      body: { pinned },
    }),

  getKnowledgeBindings: (workspaceId: string) =>
    apiRequest<WorkspaceKnowledgeSettings>(`/workspaces/${workspaceId}/knowledge-bindings`),

  listArchiveProposals: (workspaceId: string) =>
    apiRequest<ArchiveProposalRecord[]>(`/workspaces/${workspaceId}/archive-proposals`),

  updateKnowledgeBindings: (
    workspaceId: string,
    payload: Partial<WorkspaceKnowledgeSettings>,
  ) =>
    apiRequest<WorkspaceKnowledgeSettings>(`/workspaces/${workspaceId}/knowledge-bindings`, {
      method: 'PUT',
      body: payload,
    }),

  artifactDownloadUrl: (workspaceId: string, artifactId: string, sha256?: string) =>
    sha256
      ? `/workspaces/${workspaceId}/artifacts/${artifactId}/download?expected_sha256=${encodeURIComponent(sha256)}`
      : `/workspaces/${workspaceId}/artifacts/${artifactId}/download`,

  artifactInlineUrl: (workspaceId: string, artifactId: string, sha256?: string) =>
    sha256
      ? `/workspaces/${workspaceId}/artifacts/${artifactId}/download?inline=1&expected_sha256=${encodeURIComponent(sha256)}`
      : `/workspaces/${workspaceId}/artifacts/${artifactId}/download?inline=1`,

  artifactContent: (workspaceId: string, artifactId: string) =>
    apiRequest<{
      artifact: AgentArtifactRecord;
      content: string;
      truncated?: boolean;
      is_binary: boolean;
    }>(`/workspaces/${workspaceId}/artifacts/${artifactId}/content`),

  async streamRun(
    workspaceId: string,
    payload: AgentRunCreatePayload,
    onEvent: (ev: WorkspaceStreamEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    const res = await fetch(`/workspaces/${workspaceId}/runs/stream`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify(payload),
      signal,
    });
    if (res.status === 401) {
      triggerUnauthorized();
      throw new Error('登录已过期，请重新登录');
    }
    if (!res.ok || !res.body) {
      const text = await res.text().catch(() => '');
      throw new Error(text || `运行失败（HTTP ${res.status}）`);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    let completed = false;
    const accept = (block: string) => {
      let name = 'message';
      const lines: string[] = [];
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) name = line.slice(6).trim();
        if (line.startsWith('data:')) lines.push(line.slice(5).trimStart());
      }
      if (!lines.length) return;
      let data: Record<string, unknown>;
      try { data = JSON.parse(lines.join('\n')) as Record<string, unknown>; }
      catch { throw new Error('执行进度数据不完整，请重新打开会话读取已保存记录。'); }
      if (name === 'done') completed = true;
      if (name !== 'reasoning') onEvent({ event: name, data });
    };
    try {
      while (true) {
        const { value, done } = await reader.read();
        buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
        buffer = buffer.replace(/\r\n/g, '\n');
        const blocks = buffer.split('\n\n');
        buffer = blocks.pop() || '';
        for (const block of blocks) accept(block);
        if (done) { if (buffer.trim()) accept(buffer); break; }
      }
      if (!completed) throw new Error('执行连接中断，已保存记录不会丢失，请在当前会话检查进度或重试。');
    } finally { reader.releaseLock(); }
  },
};
