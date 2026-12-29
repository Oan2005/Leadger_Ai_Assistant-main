export interface Session {
  access_token: string;
  refresh_token: string;
  user_id: string;
}

const KEY = 'leadger.session';
const EXPIRED_EVENT = 'leadger:session-expired';

let memory: Session | null = null;

function read(): Session | null {
  if (memory) return memory;
  try {
    const raw = localStorage.getItem(KEY);
    memory = raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    memory = null;
  }
  return memory;
}

export const tokenStore = {
  get: read,
  set(session: Session) {
    memory = session;
    try {
      localStorage.setItem(KEY, JSON.stringify(session));
    } catch {
      /* storage unavailable: session lives in memory for this tab */
    }
  },
  update(patch: Partial<Session>) {
    const current = read();
    if (current) tokenStore.set({ ...current, ...patch });
  },
  clear() {
    memory = null;
    try {
      localStorage.removeItem(KEY);
    } catch {
      /* ignore */
    }
  },
  /** Ends the session here; `notice` (an English i18n key) is shown on the sign-in page instead of "session expired". */
  notifyExpired(notice?: string) {
    tokenStore.clear();
    window.dispatchEvent(new CustomEvent<string | undefined>(EXPIRED_EVENT, { detail: notice }));
  },
  onExpired(handler: (notice?: string) => void) {
    const listener = (e: Event) => handler((e as CustomEvent<string | undefined>).detail);
    window.addEventListener(EXPIRED_EVENT, listener);
    return () => window.removeEventListener(EXPIRED_EVENT, listener);
  },
};
