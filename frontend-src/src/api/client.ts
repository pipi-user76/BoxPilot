export interface ApiErrorDetail {
  code?: string;
  message?: string;
  reason?: string;
}

export class ApiError extends Error {
  status: number;
  code: string;
  detail: unknown;

  constructor(status: number, message: string, code = 'API_ERROR', detail?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export interface RequestOptions extends Omit<RequestInit, 'body'> {
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined | null>;
}

let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export function triggerUnauthorized(): void {
  if (unauthorizedHandler) {
    unauthorizedHandler();
  }
}

export function buildUrl(
  path: string,
  query?: Record<string, string | number | boolean | undefined | null>,
): string {
  if (!query) return path;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== '') {
      params.set(key, String(value));
    }
  }
  const qs = params.toString();
  return qs ? `${path}?${qs}` : path;
}

export function extractErrorMessage(payload: unknown, status: number): { message: string; code: string } {
  if (payload && typeof payload === 'object') {
    const record = payload as Record<string, unknown>;
    const detail = record.detail;
    if (detail && typeof detail === 'object') {
      const detailObj = detail as ApiErrorDetail;
      if (typeof detailObj.message === 'string' && detailObj.message) {
        return {
          message: detailObj.message,
          code: typeof detailObj.code === 'string' ? detailObj.code : `HTTP_${status}`,
        };
      }
    }
    if (typeof detail === 'string' && detail) {
      return { message: detail, code: `HTTP_${status}` };
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as Record<string, unknown>;
      if (first && typeof first.msg === 'string') {
        return { message: first.msg, code: 'VALIDATION_ERROR' };
      }
    }
  }
  return { message: `请求失败（${status}）`, code: `HTTP_${status}` };
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, query, headers: customHeaders, ...init } = options;
  const url = buildUrl(path, query);
  const headers = new Headers(customHeaders);
  if (!headers.has('Accept')) {
    headers.set('Accept', 'application/json');
  }

  let fetchBody: BodyInit | undefined;
  if (body instanceof FormData || body instanceof Blob || typeof body === 'string') {
    fetchBody = body;
  } else if (body !== undefined) {
    if (!headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json');
    }
    fetchBody = JSON.stringify(body);
  }

  const response = await fetch(url, {
    ...init,
    credentials: 'same-origin',
    headers,
    body: fetchBody,
  });

  if (response.status === 204) {
    return undefined as T;
  }

  let payload: unknown = null;
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
  } else {
    try {
      const text = await response.text();
      payload = text || null;
    } catch {
      payload = null;
    }
  }

  if (!response.ok) {
    if (response.status === 401 && unauthorizedHandler && !path.startsWith('/auth/')) {
      unauthorizedHandler();
    }
    const { message, code } = extractErrorMessage(payload, response.status);
    throw new ApiError(response.status, message, code, payload);
  }

  return payload as T;
}
