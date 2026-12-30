import { t } from '@/lib/i18n';
import { tokenStore } from '@/lib/auth/tokens';
import { formatDate, formatNumber } from '@/lib/format';
import type { RefreshResponse } from './types';

export class ApiError extends Error {
  constructor(public status: number, message: string, public body?: unknown) {
    super(message);
    this.name = 'ApiError';
  }
}

const BASE = (import.meta.env.VITE_API_BASE_URL ?? '/api').replace(/\/$/, '');
const NETWORK_MESSAGE = "Can't reach the Leadger server. Check that the backend is running and try again.";
/** The company requires Google or Microsoft sign-in, and this session started with a password. */
const SSO_REQUIRED = /* i18n */ 'Your workspace signs in with Google or Microsoft. Use one of those buttons to sign in.';

function isSsoRequired(body: unknown): boolean {
  const detail = (body as { detail?: unknown } | null)?.detail;
  return !!detail && typeof detail === 'object' && (detail as { code?: unknown }).code === 'sso_required';
}

type Query = Record<string, string | number | undefined | null>;

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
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

/** 429 from app/rate_limit.py: the wait comes from Retry-After, so the message can be translated. */
function tooManyRequests(retryAfter: string | null): string {
  const seconds = Number(retryAfter);
  if (!Number.isFinite(seconds) || seconds <= 0) return t('Too many requests. Please wait a moment and try again.');
  if (seconds < 90) return t('Too many requests. Please try again in {n} seconds.', { n: Math.ceil(seconds) });
  if (seconds < 5400) return t('Too many requests. Please try again in {n} minutes.', { n: Math.ceil(seconds / 60) });
  return t('Too many requests. Please try again in {n} hours.', { n: Math.ceil(seconds / 3600) });
}

/** Plan limits (app/usage_limits.py) carry a code, so the message can be shown in the user's language. */
function planLimitMessage(body: unknown): string | null {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (!detail || typeof detail !== 'object' || Array.isArray(detail)) return null;
  const { code, limit, resets_at, feature, email, domain } = detail as {
    code?: unknown; limit?: unknown; resets_at?: unknown; feature?: unknown; email?: unknown; domain?: unknown;
  };
  const n = typeof limit === 'number' ? formatNumber(limit) : null;
  switch (code) {
    case 'daily_question_limit': {
      const at = typeof resets_at === 'string' ? formatDate(resets_at, { timeStyle: 'short' }) : '';
      if (n && at) return t('Your company has used all {n} questions for today. Questions open again at {time}.', { n, time: at });
      return t('Your company has used all its questions for today. Please try again tomorrow.');
    }
    case 'member_limit':
      return n
        ? t('Your plan allows {n} members, including pending invitations. Revoke an invitation or remove someone to invite more.', { n })
        : t('Your plan’s member limit has been reached.');
    case 'workspace_full':
      return t('This workspace has reached its member limit. Ask your administrator to make room, then open the invitation again.');
    case 'storage_limit':
      return t('This upload would go over your plan’s storage limit. Delete documents you no longer need to make room.');
    case 'plan_feature':
      return feature === 'department_documents' || feature === 'audit_log' || feature === 'sso' || feature === 'slack'
        ? t('This is part of the Max plan. Ask your administrator about upgrading.')
        : t('This is part of the Pro and Max plans. Ask your administrator about upgrading.');
    // Google and Microsoft sign-in (app/auth/sso.py).
    case 'sso_required':
      return t(SSO_REQUIRED);
    case 'no_workspace':
      return typeof email === 'string'
        ? t('No workspace has invited {email} yet. Ask your administrator for an invitation.', { email })
        : null;
    case 'domain_unverified':
      return typeof domain === 'string'
        ? t('Sign in once with your Google or Microsoft account at {domain} to show that it’s your company’s domain, then try again.', { domain })
        : null;
    default:
      return null;
  }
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
  if (status === 404) return /* i18n */ 'The requested item was not found.';
  if (status >= 500) return /* i18n */ 'The server ran into a problem. Please try again in a moment.';
  return t('Request failed ({status}).', { status });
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
        throw new ApiError(401, /* i18n */ 'Your session has expired. Please sign in again.');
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
    // A password session in a workspace that now requires Google or Microsoft: back to sign-in, with why.
    else if (res.status === 403 && auth && isSsoRequired(body)) tokenStore.notifyExpired(SSO_REQUIRED);
    const message =
      planLimitMessage(body) ?? (res.status === 429 ? tooManyRequests(res.headers.get('Retry-After')) : messageFrom(body, res.status));
    throw new ApiError(res.status, message, body);
  }
  return res;
}

export async function api<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  return (await parseBody(await request(path, opts))) as T;
}

/** Downloads a file the API sends as an attachment (signed in, so not a plain link), saving it
 * under the name in its Content-Disposition. */
export async function downloadFile(path: string, query?: Query): Promise<void> {
  const res = await request(path, { query });
  const disposition = res.headers.get('Content-Disposition') ?? '';
  const name = /filename="?([^";]+)"?/.exec(disposition)?.[1] ?? path.split('/').pop() ?? 'download';
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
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
    new Promise<{ status: number; body: unknown; retryAfter: string | null }>((resolve, reject) => {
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
        resolve({ status: xhr.status, body, retryAfter: xhr.getResponseHeader('Retry-After') });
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
    else if (result.status === 403 && isSsoRequired(result.body)) tokenStore.notifyExpired(SSO_REQUIRED);
    if (result.status < 200 || result.status >= 300) {
      const message =
        planLimitMessage(result.body) ?? (result.status === 429 ? tooManyRequests(result.retryAfter) : messageFrom(result.body, result.status));
      throw new ApiError(result.status, message, result.body);
    }
    return result.body as T;
  })();
}

/** A message for the user, in their language: fixed messages from this app and the server are
 * translated through lib/i18n/ar.ts; anything else (with names or numbers in it) shows as sent. */
export function errorMessage(err: unknown): string {
  if (err instanceof Error) return t(err.message);
  return t('Something went wrong.');
}
