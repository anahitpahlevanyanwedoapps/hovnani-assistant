import axios, { AxiosError, isAxiosError, type AxiosRequestConfig } from 'axios';
import createAuthRefresh, { type AxiosAuthRefreshRequestConfig } from 'axios-auth-refresh';
import { config } from '@/config';
import { ApiError, type ApiErrorCode, type AuthResponse } from './types';

/**
 * HTTP layer = axios + axios-auth-refresh.
 *
 * Security model:
 *  - Access token (short-lived JWT) lives ONLY in memory (tokenStore) — never localStorage.
 *  - Refresh token is an httpOnly cookie set by the backend; JS never sees it (`withCredentials` sends it).
 *  - Every request sends `X-Requested-With` so the backend can reject cross-site requests (CSRF).
 *  - On 401, axios-auth-refresh pauses other requests, calls /auth/refresh ONCE, then retries them.
 */

// ---------- token store (memory only) ----------
let accessToken: string | null = null;
export const tokenStore = {
  get: () => accessToken,
  set: (token: string | null) => {
    accessToken = token;
  },
};

// ---------- session-expired event (AuthProvider listens) ----------
const sessionExpiredListeners = new Set<() => void>();
export function onSessionExpired(listener: () => void): () => void {
  sessionExpiredListeners.add(listener);
  return () => sessionExpiredListeners.delete(listener);
}

// ---------- axios instance ----------
export const http = axios.create({
  baseURL: config.apiBaseUrl,
  withCredentials: true,
  timeout: 30_000,
  headers: { 'X-Requested-With': 'XMLHttpRequest' },
});

// Attach the current access token to every request (also to retries after a refresh).
http.interceptors.request.use((req) => {
  const token = tokenStore.get();
  if (token) req.headers.Authorization = `Bearer ${token}`;
  return req;
});

// ---------- refresh ----------
// The app also calls refresh directly on start-up; share one in-flight call so the
// refresh token is never used twice at the same time (rotation would revoke it).
let refreshPromise: Promise<AuthResponse> | null = null;

export function refreshSession(): Promise<AuthResponse> {
  refreshPromise ??= http
    .post<AuthResponse>('/auth/refresh', undefined, { skipAuthRefresh: true } as AxiosAuthRefreshRequestConfig)
    .then((res) => {
      tokenStore.set(res.data.accessToken);
      return res.data;
    })
    .finally(() => {
      refreshPromise = null;
    });
  return refreshPromise;
}

createAuthRefresh(
  http,
  async () => {
    try {
      await refreshSession();
    } catch (err) {
      tokenStore.set(null);
      sessionExpiredListeners.forEach((l) => l());
      throw err;
    }
  },
  {
    statusCodes: [401],
    // false = requests that fail with 401 *while* a refresh is running also wait for that same refresh
    // (the lib still makes only one refresh call). With the default (true) they'd be rejected instead.
    deduplicateRefresh: false,
  },
);

// ---------- errors: turn every failure into our ApiError ----------
// Registered AFTER the refresh interceptor so that one still sees the raw 401.
http.interceptors.response.use(undefined, (error: unknown) => Promise.reject(toApiError(error)));

function toApiError(error: unknown): unknown {
  if (error instanceof ApiError || axios.isCancel(error)) return error;
  if (!isAxiosError(error)) return error;
  if (!error.response) return new ApiError(0, 'network_error'); // offline, DNS, timeout, CORS…
  const { status, data } = error.response as { status: number; data?: { code?: ApiErrorCode; message?: string } };
  return new ApiError(status, data?.code ?? statusToCode(status), data?.message);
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
/** Public endpoints (login, register…) must never trigger a refresh: their 401 means "wrong password". */
export const publicRequest: AxiosAuthRefreshRequestConfig = { skipAuthRefresh: true };

export const api = {
  get: <T>(url: string, cfg?: AxiosRequestConfig) => http.get<T>(url, cfg).then((r) => r.data),
  post: <T>(url: string, body?: unknown, cfg?: AxiosRequestConfig) => http.post<T>(url, body, cfg).then((r) => r.data),
  delete: <T = void>(url: string, cfg?: AxiosRequestConfig) => http.delete<T>(url, cfg).then((r) => r.data),
};

export type { AxiosError };
