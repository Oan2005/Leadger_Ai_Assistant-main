import { ssoApi } from '@/lib/api/services';

/**
 * Google and Microsoft sign-in, the browser's part (OAuth with PKCE; the server's part is
 * app/auth/sso.py). A random code verifier stays in this tab's sessionStorage; only its SHA-256 goes
 * to the server and the provider. The provider sends the browser back to /auth/callback with a code,
 * which is only useful together with the verifier, so a code caught on the way can't be used elsewhere.
 */

const KEY = 'leadger.sso';
// A sign-in left half-way is forgotten after this long.
const MAX_AGE_MS = 15 * 60_000;

interface Pending {
  verifier: string;
  provider: string;
  /** Where to go once signed in. */
  next?: string;
  at: number;
}

function base64Url(buffer: ArrayBuffer): string {
  let binary = '';
  for (const b of new Uint8Array(buffer)) binary += String.fromCharCode(b);
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

/** 48 random bytes as base64url: 64 characters, all allowed in a PKCE verifier (RFC 7636). */
const randomVerifier = () => base64Url(crypto.getRandomValues(new Uint8Array(48)).buffer);

/** Sends the browser to Google or Microsoft; the promise rejects when it can't. */
export async function beginSsoSignIn(provider: string, next?: string): Promise<void> {
  const verifier = randomVerifier();
  const challenge = base64Url(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier)));
  const { url } = await ssoApi.start(provider, challenge);
  const pending: Pending = { verifier, provider, next, at: Date.now() };
  sessionStorage.setItem(KEY, JSON.stringify(pending));
  window.location.assign(url);
}

/** The sign-in this tab started, once: it is removed as it is read. Null when there is none or it's stale. */
export function takePendingSsoSignIn(): Pending | null {
  let pending: Pending | null = null;
  try {
    const raw = sessionStorage.getItem(KEY);
    sessionStorage.removeItem(KEY);
    pending = raw ? (JSON.parse(raw) as Pending) : null;
  } catch {
    return null;
  }
  if (!pending?.verifier || Date.now() - pending.at > MAX_AGE_MS) return null;
  return pending;
}
