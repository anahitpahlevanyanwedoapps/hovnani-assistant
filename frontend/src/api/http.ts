import axios, { isAxiosError, type AxiosRequestConfig } from 'axios';
import { config } from '@/config';
import { ApiError, KNOWN_ERROR_CODES, type ApiErrorCode } from './types';

/**
 * HTTP layer = one axios instance.
 *
 *  - Session = httpOnly cookie "session" set by the backend. JS never sees it; `withCredentials` sends it.
 *  - Every request sends `X-Requested-With` (same-origin XHR marker).
 *  - A 401 from a protected call means the session is over: listeners (AuthProvider) clear the user,
 *    and the route guard sends the user to /login.
 */

declare module 'axios' {
  interface AxiosRequestConfig {
    /** true for public calls (login, register, logout, start-up /users/me): their 401 isn't "session expired" */
    skipAuthRedirect?: boolean;
  }
}

export const http = axios.create({
  baseURL: config.apiBaseUrl,
  withCredentials: true,
  timeout: 30_000,
  headers: { 'X-Requested-With': 'XMLHttpRequest' },
});

// ---------- session-ended event (AuthProvider listens) ----------
const unauthorizedListeners = new Set<() => void>();
export function onUnauthorized(listener: () => void): () => void {
  unauthorizedListeners.add(listener);
  return () => unauthorizedListeners.delete(listener);
}

// ---------- errors: turn every failure into our ApiError ----------
http.interceptors.response.use(undefined, (error: unknown) => {
  const apiError = toApiError(error);
  if (
    apiError instanceof ApiError &&
    apiError.status === 401 &&
    isAxiosError(error) &&
    !error.config?.skipAuthRedirect
  ) {
    unauthorizedListeners.forEach((l) => l());
  }
  return Promise.reject(apiError);
});

function toApiError(error: unknown): unknown {
  if (error instanceof ApiError || axios.isCancel(error)) return error;
  if (!isAxiosError(error)) return error;
  if (!error.response) return new ApiError(0, 'network_error'); // offline, DNS, timeout…
  const { status, data } = error.response as { status: number; data?: { detail?: unknown } };
  // FastAPI Users: { detail: "LOGIN_BAD_CREDENTIALS" } or { detail: { code: "REGISTER_INVALID_PASSWORD", reason } }
  const detail = data?.detail;
  const raw = typeof detail === 'string' ? detail : (detail as { code?: unknown } | null | undefined)?.code;
  return new ApiError(status, isKnownCode(raw) ? raw : statusToCode(status));
}

function isKnownCode(value: unknown): value is ApiErrorCode {
  return typeof value === 'string' && (KNOWN_ERROR_CODES as readonly string[]).includes(value);
}

function statusToCode(status: number): ApiErrorCode {
  switch (status) {
    case 401:
      return 'unauthorized';
    case 403:
      return 'forbidden';
    case 404:
      return 'not_found';
    case 422:
      return 'validation_error';
    case 429:
      return 'rate_limited';
    default:
      return 'unknown';
  }
}

// ---------- tiny typed helpers ----------
export const publicRequest: AxiosRequestConfig = { skipAuthRedirect: true };

export const api = {
  get: <T>(url: string, cfg?: AxiosRequestConfig) => http.get<T>(url, cfg).then((r) => r.data),
  post: <T>(url: string, body?: unknown, cfg?: AxiosRequestConfig) => http.post<T>(url, body, cfg).then((r) => r.data),
  delete: <T = void>(url: string, cfg?: AxiosRequestConfig) => http.delete<T>(url, cfg).then((r) => r.data),
};
