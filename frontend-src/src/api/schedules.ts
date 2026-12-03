import { apiRequest } from './client';
import type { ScheduleCreate, ScheduleRecord, ScheduleUpdate, TaskRecord } from '../types';

export const schedulesApi = {
  list: () => apiRequest<ScheduleRecord[]>('/schedules'),
  create: (payload: ScheduleCreate) =>
    apiRequest<ScheduleRecord>('/schedules', { method: 'POST', body: payload }),
  update: (scheduleId: string, payload: ScheduleUpdate) =>
    apiRequest<ScheduleRecord>(`/schedules/${encodeURIComponent(scheduleId)}`, {
      method: 'PATCH',
      body: payload,
    }),
  edit: (scheduleId: string, payload: ScheduleCreate) =>
    apiRequest<ScheduleRecord>(`/schedules/${encodeURIComponent(scheduleId)}`, {
      method: 'PUT',
      body: payload,
    }),
  delete: (scheduleId: string) =>
    apiRequest<void>(`/schedules/${encodeURIComponent(scheduleId)}`, { method: 'DELETE' }),
  runNow: (scheduleId: string) =>
    apiRequest<TaskRecord>(`/schedules/${encodeURIComponent(scheduleId)}/run`, {
      method: 'POST',
    }),
  listRuns: (scheduleId: string, limit = 20) =>
    apiRequest<TaskRecord[]>(`/schedules/${encodeURIComponent(scheduleId)}/runs`, {
      query: { limit },
    }),
  openWorkspace: (scheduleId: string) =>
    apiRequest<{ workspace_id: string; name: string }>(
      `/schedules/${encodeURIComponent(scheduleId)}/workspace`,
      { method: 'POST' },
    ),
};
