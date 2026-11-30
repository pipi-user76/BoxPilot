import { apiRequest } from './client';
import type { NotificationList } from '../types';

export const notificationsApi = {
  list: (limit = 20, unreadOnly = false) =>
    apiRequest<NotificationList>('/notifications', {
      query: { limit, unread_only: unreadOnly || undefined },
    }),
  unreadCount: () => apiRequest<{ unread: number }>('/notifications/unread'),
  markRead: (notificationId: string) =>
    apiRequest<void>(`/notifications/${encodeURIComponent(notificationId)}/read`, {
      method: 'POST',
    }),
  markAllRead: () =>
    apiRequest<{ updated: number }>('/notifications/read-all', { method: 'POST' }),
};
