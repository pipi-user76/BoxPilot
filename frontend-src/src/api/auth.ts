import { apiRequest } from './client';
import type {
  AuthResponse,
  BootstrapResponse,
  LoginRequest,
  NewUserRequest,
  PasswordResetRequest,
  RegisterRequest,
  UserRecord,
} from '../types';

export const authApi = {
  bootstrap: () => apiRequest<BootstrapResponse>('/auth/bootstrap'),
  login: (payload: LoginRequest) =>
    apiRequest<AuthResponse>('/auth/login', { method: 'POST', body: payload }),
  register: (payload: RegisterRequest) =>
    apiRequest<AuthResponse>('/auth/register', { method: 'POST', body: payload }),
  logout: () => apiRequest<{ ok: boolean }>('/auth/logout', { method: 'POST' }),
  me: () => apiRequest<UserRecord>('/auth/me'),
  listUsers: () => apiRequest<UserRecord[]>('/auth/users'),
  createUser: (payload: NewUserRequest) =>
    apiRequest<UserRecord>('/auth/users', { method: 'POST', body: payload }),
  deleteUser: (userId: string) =>
    apiRequest<void>(`/auth/users/${encodeURIComponent(userId)}`, { method: 'DELETE' }),
  resetPassword: (userId: string, payload: PasswordResetRequest) =>
    apiRequest<void>(`/auth/users/${encodeURIComponent(userId)}/password`, {
      method: 'POST',
      body: payload,
    }),
};
