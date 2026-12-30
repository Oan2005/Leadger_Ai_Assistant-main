import type {
  CompanyAnalytics,
  CompanyMember,
  CountByLabel,
  DailyCount,
  DashboardData,
  FlaggedData,
  RecentActivity,
  StorageUsage,
} from './types';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/;
const PHONE = /^\+?[\d\s().-]{4,}$/;
const ROLES = new Set(['admin', 'hr', 'employee']);

const num = (v: unknown, fallback = 0) => {
  const n = typeof v === 'number' ? v : typeof v === 'string' ? parseFloat(v) : NaN;
  return Number.isFinite(n) ? n : fallback;
};
const numOrNull = (v: unknown) => {
  const n = num(v, NaN);
  return Number.isFinite(n) ? n : null;
};

/**
 * GET /company/users returns raw `SELECT *` rows (positional arrays), so fields are
 * identified by shape: UUIDs (user_id first, then company_id), email, role, timestamp, phone, name.
 */
export function toMember(row: unknown): CompanyMember | null {
  if (row && typeof row === 'object' && !Array.isArray(row)) {
    const r = row as Record<string, unknown>;
    if (typeof r.user_id !== 'string') return null;
    return {
      user_id: r.user_id,
      company_id: String(r.company_id ?? ''),
      full_name: String(r.full_name ?? ''),
      email: String(r.email ?? ''),
      role: String(r.role ?? 'employee'),
      phone: r.phone ? String(r.phone) : null,
      created_at: r.created_at ? String(r.created_at) : null,
      department_ids: null,
    };
  }
  if (!Array.isArray(row)) return null;

  const strings = row.filter((v): v is string => typeof v === 'string');
  const used = new Set<string>();
  const take = (pred: (s: string) => boolean) => {
    const hit = strings.find((s) => !used.has(s) && pred(s));
    if (hit !== undefined) used.add(hit);
    return hit;
  };

  const user_id = take((s) => UUID.test(s));
  const company_id = take((s) => UUID.test(s));
  const email = take((s) => s.includes('@'));
  const role = take((s) => ROLES.has(s.toLowerCase()));
  const created_at = take((s) => ISO_DATE.test(s));
  const phone = take((s) => PHONE.test(s));
  const full_name = take((s) => s.trim().length > 0);

  if (!user_id) return null;
  return {
    user_id,
    company_id: company_id ?? '',
    full_name: full_name ?? '',
    email: email ?? '',
    role: role ?? 'employee',
    phone: phone ?? null,
    created_at: created_at ?? null,
    department_ids: null,
  };
}

export function toMembers(body: unknown): CompanyMember[] {
  const rows = (body as { users?: unknown[] } | null)?.users;
  if (!Array.isArray(rows)) return [];
  const ownerId = (body as { owner_id?: unknown }).owner_id;
  // { user_id: department ids } for those in a department; null when the server couldn't read them.
  const raw = (body as { departments?: unknown }).departments;
  const departments = raw && typeof raw === 'object' && !Array.isArray(raw) ? (raw as Record<string, unknown>) : null;
  return rows
    .map(toMember)
    .filter((m): m is CompanyMember => m !== null)
    .map((m) => {
      const ids = departments?.[m.user_id];
      return {
        ...m,
        is_owner: m.user_id === ownerId,
        department_ids: departments ? (Array.isArray(ids) ? ids.map(String) : []) : null,
      };
    });
}

export function toStorage(body: unknown): StorageUsage {
  const kb = (body as { knowleadge_base?: Record<string, unknown> } | null)?.knowleadge_base;
  if (!kb) throw new Error(/* i18n */ 'Storage information is unavailable.');
  const used = num(kb.used_vectors);
  // chunk_limit is the company plan's limit. Servers from before plans reported remaining=0 while
  // nothing was stored, so without it the limit is only known once something is.
  const planLimit = kb.chunk_limit != null ? num(kb.chunk_limit) : null;
  const remaining = planLimit !== null ? Math.max(0, planLimit - used) : used > 0 ? num(kb.remaining_vectors) : null;
  const limit = planLimit ?? (remaining !== null ? used + remaining : null);
  return {
    namespace: String(kb.namespace_name ?? ''),
    used,
    remaining,
    limit,
    percent: Math.min(100, Math.max(0, num(kb.usage_precentage))),
  };
}

const counts = (rows: unknown, key: string): CountByLabel[] =>
  Array.isArray(rows)
    ? rows
        .map((r) => ({ label: String((r as Record<string, unknown>)[key] ?? 'unclassified'), count: num((r as Record<string, unknown>).count) }))
        .sort((a, b) => b.count - a.count)
    : [];

const daily = (rows: unknown): DailyCount[] =>
  Array.isArray(rows)
    ? rows.map((r) => {
        const o = r as Record<string, unknown>;
        return { date: String(o.date ?? '').slice(0, 10), count: num(o.questions ?? o.count) };
      })
    : [];

export function toAnalytics(body: unknown): CompanyAnalytics {
  const b = (body ?? {}) as Record<string, unknown>;
  const o = (b.overview ?? {}) as Record<string, unknown>;
  return {
    overview: {
      active_users: num(o.active_users),
      total_questions: num(o.total_questions),
      avg_confidence: numOrNull(o.avg_confidence),
      avg_response_time_ms: numOrNull(o.avg_response_time_ms),
      unresolved_questions: num(o.unresolved_questions),
      hr_reviews: num(o.hr_reviews),
    },
    sentiment: counts(b.sentiment_distribution, 'sentiment'),
    topics: counts(b.topics, 'topic'),
    questionsOverTime: daily(b.questions_over_time),
  };
}

function toActivity(row: unknown): RecentActivity {
  const o = (row ?? {}) as Record<string, unknown>;
  return {
    conversation_id: String(o.conversation_id ?? ''),
    employee: String(o.employee ?? ''),
    role: o.role ? (String(o.role) as RecentActivity['role']) : null,
    topic: o.topic ? String(o.topic) : null,
    created_at: String(o.created_at ?? ''),
    question: String(o.question ?? ''),
    answer: String(o.answer ?? ''),
    confidence: numOrNull(o.confidence),
  };
}

export function toDashboard(body: unknown): DashboardData {
  const raw = (body as { recent_activities?: unknown[] } | null)?.recent_activities;
  return { ...toAnalytics(body), recentActivity: Array.isArray(raw) ? raw.map(toActivity) : [] };
}

export const toQuestions = (body: unknown): RecentActivity[] => {
  const raw = (body as { questions?: unknown[] } | null)?.questions;
  return Array.isArray(raw) ? raw.map(toActivity) : [];
};

export function toFlagged(body: unknown): FlaggedData {
  const b = (body ?? {}) as { questions?: unknown[]; limit?: unknown };
  return {
    limit: numOrNull(b.limit),
    questions: (Array.isArray(b.questions) ? b.questions : []).map((row) => {
      const o = row as Record<string, unknown>;
      return {
        ...toActivity(row),
        unresolved: o.unresolved === true,
        needs_hr_review: o.needs_hr_review === true,
        missing_document: o.missing_document === true,
        approved_answer_id: typeof o.approved_answer_id === 'string' ? o.approved_answer_id : null,
      };
    }),
  };
}
