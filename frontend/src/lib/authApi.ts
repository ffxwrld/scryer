import type {
  AuthTokenResponse,
  AuthUserDTO,
  LoginPayload,
  LogoutResponse,
  RegisterPayload,
} from '../types/auth';
import type { ApiErrorPayload } from '../types/market';
import { getAccessToken } from './authTokenStore';
import { MarketApiError } from './marketApi';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '';

async function parseAuthErrorResponse(response: Response): Promise<MarketApiError> {
  try {
    const body = (await response.json()) as Partial<ApiErrorPayload>;
    if (typeof body.error_code === 'string' && body.error_code.length > 0) {
      const meta =
        body.meta && typeof body.meta === 'object' && !Array.isArray(body.meta)
          ? body.meta
          : {};
      return new MarketApiError(body.error_code, meta, response.status);
    }
  } catch {
    // Non-JSON error response falls through to ERR_HTTP_ERROR
  }
  return new MarketApiError('ERR_HTTP_ERROR', { status: response.status }, response.status);
}

async function requestAuthJson<T>(
  url: string,
  options: RequestInit & { signal?: AbortSignal } = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  if (!headers.has('Accept')) {
    headers.set('Accept', 'application/json');
  }

  let response: Response;
  try {
    response = await fetch(url, {
      ...options,
      credentials: 'include',
      headers,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    throw new MarketApiError('ERR_NETWORK', {});
  }

  if (!response.ok) {
    throw await parseAuthErrorResponse(response);
  }

  return (await response.json()) as T;
}

export function registerUser(
  payload: RegisterPayload,
  signal?: AbortSignal,
): Promise<AuthTokenResponse> {
  return requestAuthJson<AuthTokenResponse>(`${API_BASE}/api/v1/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  });
}

export function loginUser(
  payload: LoginPayload,
  signal?: AbortSignal,
): Promise<AuthTokenResponse> {
  return requestAuthJson<AuthTokenResponse>(`${API_BASE}/api/v1/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  });
}

export function refreshSession(signal?: AbortSignal): Promise<AuthTokenResponse> {
  return requestAuthJson<AuthTokenResponse>(`${API_BASE}/api/v1/auth/refresh`, {
    method: 'POST',
    signal,
  });
}

export function logoutUser(signal?: AbortSignal): Promise<LogoutResponse> {
  return requestAuthJson<LogoutResponse>(`${API_BASE}/api/v1/auth/logout`, {
    method: 'POST',
    signal,
  });
}

export function fetchCurrentUser(
  accessToken?: string,
  signal?: AbortSignal,
): Promise<AuthUserDTO> {
  const token = accessToken ?? getAccessToken();
  const headers: Record<string, string> = {};
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return requestAuthJson<AuthUserDTO>(`${API_BASE}/api/v1/auth/me`, {
    method: 'GET',
    headers,
    signal,
  });
}
