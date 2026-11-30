import { apiRequest } from './client';
import type { AnnotationCreate, AnnotationRecord, TagRecord } from '../types';

export const tagsApi = {
  list: () => apiRequest<TagRecord[]>('/tags'),
  create: (name: string) =>
    apiRequest<TagRecord>('/tags', { method: 'POST', body: { names: [name] } }),
  getTaskTags: (taskId: string) =>
    apiRequest<string[]>(`/tasks/${encodeURIComponent(taskId)}/tags`),
  putTaskTags: (taskId: string, names: string[]) =>
    apiRequest<string[]>(`/tasks/${encodeURIComponent(taskId)}/tags`, {
      method: 'PUT',
      body: { names },
    }),
  getDocumentTags: (documentId: string) =>
    apiRequest<string[]>(`/kb/documents/${encodeURIComponent(documentId)}/tags`),
  putDocumentTags: (documentId: string, names: string[]) =>
    apiRequest<string[]>(`/kb/documents/${encodeURIComponent(documentId)}/tags`, {
      method: 'PUT',
      body: { names },
    }),
  listAnnotations: (taskId: string) =>
    apiRequest<AnnotationRecord[]>(`/tasks/${encodeURIComponent(taskId)}/annotations`),
  addAnnotation: (taskId: string, payload: AnnotationCreate) =>
    apiRequest<AnnotationRecord>(`/tasks/${encodeURIComponent(taskId)}/annotations`, {
      method: 'POST',
      body: payload,
    }),
  updateAnnotation: (annotationId: string, note: string) =>
    apiRequest<AnnotationRecord>(`/annotations/${encodeURIComponent(annotationId)}`, {
      method: 'PATCH',
      body: { note },
    }),
  deleteAnnotation: (annotationId: string) =>
    apiRequest<{ deleted: boolean }>(`/annotations/${encodeURIComponent(annotationId)}`, {
      method: 'DELETE',
    }),
};
