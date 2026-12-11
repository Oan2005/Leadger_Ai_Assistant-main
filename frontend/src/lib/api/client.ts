import { tokenStore } from '@/lib/auth/tokens';
import type { RefreshResponse } from './types';

export class ApiError extends Error {
  constructor(public status: number, message: string, public body?: unknown) {
    super(message);
    this.name = 'ApiError';
  }
}

const BASE = (import.meta.env.VITE_API_BASE_URL ?? '/api').replace(/\/$/, '');
const NETWORK_MESSAGE = "Can't reach the Leadger server. Check that the backend is running and try again.";

type Query = Record<string, string | number | undefined | null>;

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'DELETE';
  query?: Query;
  json?: unknown;
  auth?: boolean;
  signal?: AbortSignal;
}

export function buildUrl(path: string, query?: Query) {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(query ?? {})) {
    if (v !== undefined && v !== null && v !== '') qs.set(k, String(v));
  }
  const s = qs.toString();
  return `${BASE}${path}${s ? `?${s}` : ''}`;
}

function messageFrom(body: unknown, status: number): string {
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === 'string' && detail !== 'Internal Server Error') return detail;
    if (detail && typeof detail === 'object' && typeof (detail as { message?: unknown }).message === 'string') {
      return (detail as { message: string }).message;
    }
    if (Array.isArray(detail) && detail[0]?.msg) {
      const first = detail[0] as { msg: string; loc?: unknown[] };
      const field = first.loc?.[first.loc.length - 1];
      return field ? `${String(field).replace(/_/g, ' ')}: ${first.msg}` : first.msg;
    }
  }
  if (status === 403) return "You don't have permission to do that.";
  if (status === 404) return 'The requested item was not found.';
  if (status >= 500) return 'The server ran into a problem. Please try again in a moment.';
  return `Request failed (${status}).`;
}

async function parseBody(res: Response): Promise<unknown> {
  const text = await res.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

let refreshInFlight: Promise<boolean> | null = null;

export function refreshSession(): Promise<boolean> {
  const session = tokenStore.get();
  if (!session?.refresh_token) return Promise.resolve(false);
  refreshInFlight ??= (async () => {
    try {
      const res = await fetch(buildUrl('/refresh_token'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: session.refresh_token }),
      });
      if (!res.ok) return false;
      const data = (await res.json()) as RefreshResponse;
      tokenStore.update({ access_token: data.access_token, refresh_token: data.refresh_token });
      return true;
    } catch {
      return false;
    } finally {
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}

function authHeader(): Record<string, string> {
  const token = tokenStore.get()?.access_token;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function request(path: string, opts: RequestOptions): Promise<Response> {
  const { method = 'GET', query, json, auth = true, signal } = opts;

  const send = () =>
    fetch(buildUrl(path, query), {
      method,
      signal,
      headers: {
        ...(json !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(auth ? authHeader() : {}),
      },
      body: json !== undefined ? JSON.stringify(json) : undefined,
    });

  let res: Response;
  try {
    res = await send();
    if (res.status === 401 && auth && tokenStore.get()) {
      if (await refreshSession()) {
        res = await send();
      } else {
        tokenStore.notifyExpired();
        throw new ApiError(401, 'Your session has expired. Please sign in again.');
      }
    }
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if ((err as Error)?.name === 'AbortError') throw err;
    throw new ApiError(0, NETWORK_MESSAGE);
  }

  if (!res.ok) {
    const body = await parseBody(res);
    if (res.status === 401 && auth) tokenStore.notifyExpired();
    throw new ApiError(res.status, messageFrom(body, res.status), body);
  }
  return res;
}

export async function api<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  return (await parseBody(await request(path, opts))) as T;
}

/** Reads a Server-Sent Events response, calling onEvent with each event's parsed JSON data. */
export async function streamEvents<T>(path: string, opts: RequestOptions, onEvent: (event: T) => void): Promise<void> {
  const res = await request(path, opts);
  if (!res.body) throw new ApiError(0, NETWORK_MESSAGE);
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    let chunk: ReadableStreamReadResult<Uint8Array>;
    try {
      chunk = await reader.read();
    } catch (err) {
      if ((err as Error)?.name === 'AbortError') throw err;
      throw new ApiError(0, NETWORK_MESSAGE);
    }
    if (chunk.done) return;
    buffer += decoder.decode(chunk.value, { stream: true });
    let end: number;
    while ((end = buffer.indexOf('\n\n')) !== -1) {
      const data = buffer
        .slice(0, end)
        .split('\n')
        .filter((line) => line.startsWith('data:'))
        .map((line) => line.slice(5).trimStart())
        .join('\n');
      buffer = buffer.slice(end + 2);
      if (data) onEvent(JSON.parse(data) as T);
    }
  }
}

/** Multipart upload via XHR so the transfer phase can report byte progress. */
export function uploadFile<T>(path: string, file: File, onProgress: (fraction: number) => void): Promise<T> {
  const attempt = () =>
    new Promise<{ status: number; body: unknown }>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', buildUrl(path));
      const token = tokenStore.get()?.access_token;
      if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) onProgress(e.loaded / e.total);
      };
      xhr.upload.onload = () => onProgress(1);
      xhr.onload = () => {
        let body: unknown = xhr.responseText;
        try {
          body = JSON.parse(xhr.responseText);
        } catch {
          /* keep text */
        }
        resolve({ status: xhr.status, body });
      };
      xhr.onerror = () => reject(new ApiError(0, NETWORK_MESSAGE));
      const form = new FormData();
      form.append('file', file);
      xhr.send(form);
    });

  return (async () => {
    let result = await attempt();
    if (result.status === 401 && (await refreshSession())) {
      onProgress(0);
      result = await attempt();
    }
    if (result.status === 401) tokenStore.notifyExpired();
    if (result.status < 200 || result.status >= 300) {
      throw new ApiError(result.status, messageFrom(result.body, result.status), result.body);
    }
    return result.body as T;
  })();
}

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return 'Something went wrong.';
}
