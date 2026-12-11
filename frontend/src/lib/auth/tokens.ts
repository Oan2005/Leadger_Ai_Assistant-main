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
  notifyExpired() {
    tokenStore.clear();
    window.dispatchEvent(new Event(EXPIRED_EVENT));
  },
  onExpired(handler: () => void) {
    window.addEventListener(EXPIRED_EVENT, handler);
    return () => window.removeEventListener(EXPIRED_EVENT, handler);
  },
};
