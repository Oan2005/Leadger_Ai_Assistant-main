// Browser-local records for data the API cannot return (see README "Backend limitations").

import type { AnswerSource } from '@/lib/api/types';

function readJson<T>(store: Storage | undefined, key: string, fallback: T): T {
  try {
    const raw = store?.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

function writeJson(store: Storage | undefined, key: string, value: unknown) {
  try {
    store?.setItem(key, JSON.stringify(value));
  } catch {
    /* storage unavailable */
  }
}

const local = typeof window !== 'undefined' ? window.localStorage : undefined;
const session = typeof window !== 'undefined' ? window.sessionStorage : undefined;

/* ---------- Upload log: documents uploaded from this browser ---------- */

export type DocState = 'ready' | 'archived';
export interface LoggedDocument {
  document_id: string;
  filename: string;
  total_chunks: number;
  uploaded_at: string;
  state: DocState;
  state_changed_at: string;
}

const docsKey = (companyId: string) => `leadger.uploads.${companyId}`;

export const uploadLog = {
  list: (companyId: string) => readJson<LoggedDocument[]>(local, docsKey(companyId), []),
  save: (companyId: string, docs: LoggedDocument[]) => writeJson(local, docsKey(companyId), docs),
};

/* ---------- Company name: the API only returns it from signup / rename ---------- */

const nameKey = (companyId: string) => `leadger.company-name.${companyId}`;

export const companyName = {
  get: (companyId: string) => readJson<string | null>(local, nameKey(companyId), null),
  set: (companyId: string, name: string) => writeJson(local, nameKey(companyId), name),
};

/* ---------- Current assistant conversation (per tab) ---------- */

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  confidence?: number;
  sources?: AnswerSource[];
  /** The chat turn's server id, used to send it to HR. */
  conversation_id?: string;
  /** Set once the employee has sent this answer's question to HR. */
  hr_request_id?: string;
  error?: boolean;
  created_at: string;
}
export interface StoredConversation {
  session_id: string | null;
  messages: ChatMessage[];
}

const chatKey = (userId: string) => `leadger.chat.${userId}`;

export const conversationStore = {
  get: (userId: string) => readJson<StoredConversation>(session, chatKey(userId), { session_id: null, messages: [] }),
  set: (userId: string, convo: StoredConversation) => writeJson(session, chatKey(userId), convo),
  clear: (userId: string) => {
    try {
      session?.removeItem(chatKey(userId));
    } catch {
      /* ignore */
    }
  },
};
