export const AUTH_STORAGE_KEY = 'webtester_user_email';

type UnauthorizedHandler = (message: string) => void;
let unauthorizedHandler: UnauthorizedHandler | null = null;

export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

export function getStoredUserEmail(): string | null {
  try {
    return window.sessionStorage.getItem(AUTH_STORAGE_KEY);
  } catch {
    return null;
  }
}

export class ApiClientError extends Error {
  status: number;
  code?: string;

  constructor(message: string, status: number, code?: string) {
    super(message);
    this.name = 'ApiClientError';
    this.status = status;
    this.code = code;
  }
}

/** Which field was refused and why, e.g. "focus: String should have at most 255 characters". */
function validationReason(details: unknown): string {
  const first = Array.isArray(details) ? details[0] : null;
  if (!first?.msg) return '';
  const field = Array.isArray(first.loc) ? first.loc.filter((part: unknown) => part !== 'body').join('.') : '';
  return field ? `${field}: ${first.msg}` : String(first.msg);
}

export async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  const url =
    normalizedPath.startsWith('/api/api/') || normalizedPath === '/api/health'
      ? normalizedPath
      : `/api${normalizedPath}`;

  const mergedHeaders: Record<string, string> = {
    'Content-Type': 'application/json',
  };
  if (init?.headers) {
    const incoming = init.headers as Record<string, string>;
    Object.assign(mergedHeaders, incoming);
  }

  const response = await fetch(url, {
    ...init,
    credentials: 'include',
    headers: mergedHeaders,
  });

  if (response.status === 204) {
    return undefined as T;
  }

  const contentType = response.headers?.get?.('content-type') || '';
  const payload = contentType.includes('application/json') ? await response.json() : null;

  if (!response.ok) {
    const reason =
      payload?.error?.code === 'VALIDATION_ERROR' ? validationReason(payload.error.details) : '';
    const msg =
      (reason && `${payload.error.message} (${reason})`) ||
      payload?.error?.message ||
      payload?.detail ||
      `Request failed with status ${response.status}`;

    if (response.status === 401 && unauthorizedHandler && !normalizedPath.includes('/auth/login')) {
      unauthorizedHandler(msg);
    }

    throw new ApiClientError(msg, response.status, payload?.error?.code);
  }

  return payload as T;
}
