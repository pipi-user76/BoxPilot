import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiRequest, buildUrl, setUnauthorizedHandler, tasksApi } from '../api';

describe('API client', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    setUnauthorizedHandler(null);
  });

  it('builds query strings skipping empty/null/undefined values', () => {
    expect(buildUrl('/tasks', { q: 'abc', page: 2, status: '', task_type: undefined, extra: null })).toBe(
      '/tasks?q=abc&page=2',
    );
    expect(buildUrl('/tasks')).toBe('/tasks');
  });

  it('sends JSON payload with same-origin credentials and parses JSON response', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ id: 't1', status: 'PENDING' }), {
        status: 202,
        headers: { 'content-type': 'application/json; charset=utf-8' },
      }),
    );

    const result = await tasksApi.create({ task_type: 'WEB_DIGEST', params: { url: 'https://example.com' } });
    expect(result).toEqual({ id: 't1', status: 'PENDING' });
    expect(fetchMock).toHaveBeenCalledWith(
      '/tasks',
      expect.objectContaining({
        method: 'POST',
        credentials: 'same-origin',
      }),
    );
  });

  it('returns undefined on 204 No Content', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response(null, { status: 204 }));
    const res = await apiRequest<void>('/schedules/s1', { method: 'DELETE' });
    expect(res).toBeUndefined();
  });

  it('parses structured FastAPI detail error into ApiError and invokes 401 handler', async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: { code: 'UNAUTHORIZED', message: '请先登录' } }), {
        status: 401,
        headers: { 'content-type': 'application/json' },
      }),
    );

    await expect(apiRequest('/tasks')).rejects.toMatchObject({
      name: 'ApiError',
      status: 401,
      code: 'UNAUTHORIZED',
      message: '请先登录',
    } satisfies Partial<ApiError>);
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it('does not invoke unauthorized handler for /auth/* endpoints', async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: { code: 'INVALID_CREDENTIALS', message: '用户名或密码不正确' } }), {
        status: 401,
        headers: { 'content-type': 'application/json' },
      }),
    );

    await expect(apiRequest('/auth/login', { method: 'POST', body: {} })).rejects.toThrow('用户名或密码不正确');
    expect(onUnauthorized).not.toHaveBeenCalled();
  });
});
