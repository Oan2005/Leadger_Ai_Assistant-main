// Shapes mirror the FastAPI handlers in app/auth, app/routes and app/database/crud.

export type KnownRole = 'admin' | 'hr' | 'employee';
export type Role = KnownRole | (string & {});

export interface CurrentUser {
  user_id: string;
  company_id: string;
  full_name: string;
  email: string;
  role: Role;
  phone: string | null;
  /** Registered the company: the only person who can delete the workspace. */
  is_owner?: boolean;
}

export interface SignInRequest { email: string; password: string }
export interface SignInResponse {
  success: boolean;
  message: string;
  user_id: string;
  access_token: string;
  refresh_token: string;
}

export interface SignUpRequest {
  company_name: string;
  full_name: string;
  email: string;
  password: string;
  namespace: string;
  phone: string;
}
export interface SignUpResponse {
  success: boolean;
  data: { user_id: string; email: string; full_name: string; company_id: string; role: string; namespace: string };
}

export interface RefreshResponse { success: boolean; access_token: string; refresh_token: string }

export interface InvitationValidation {
  valid: boolean;
  email: string;
  role: Role;
  company_id: string;
  /** Whether it can (available) or must (required) be accepted with Google or Microsoft (Max plan). */
  sso?: { available: boolean; required: boolean };
}
export interface InvitedSignupRequest { token: string; password: string; full_name: string }
export interface InvitedSignupResponse { full_name: string; email: string; message: string }

export interface InviteRequest {
  email: string;
  role: Role;
  phone: string;
  /** Departments the person joins when they accept (Max plan). */
  department_ids?: string[];
}
export interface InviteResponse { success: boolean; data: { email: string; role: Role }; invite_url: string; email_sent: boolean; email_error: string | null }

export type InvitationStatus = 'pending' | 'accepted' | 'expired' | 'revoked';

/** One row of GET /admin/invitations (app/routes/invitations_route.py). */
export interface Invitation {
  id: string;
  email: string;
  phone: string | null;
  role: Role;
  status: InvitationStatus;
  created_at: string;
  expires_at: string;
  accepted_at: string | null;
  revoked_at: string | null;
  /** Full names of the admins involved; null when that admin has since been removed. */
  invited_by: string | null;
  revoked_by: string | null;
  /** Departments the person joins on accepting; deleted ones are left out. */
  department_ids?: string[];
}
export interface InvitationListResponse { invitations: Invitation[] }
export interface RevokeInvitationResponse { success: boolean; invitation: Invitation }

export interface CompanyMember {
  user_id: string;
  company_id: string;
  full_name: string;
  email: string;
  role: Role;
  phone: string | null;
  created_at: string | null;
  /** Registered the company: can't be removed or lose the admin role. */
  is_owner?: boolean;
  /** Their departments (department documents); null when they couldn't be read. */
  department_ids: string[] | null;
}

export interface UpdateMemberRequest { full_name?: string; phone?: string; role?: Role }
export interface UpdateProfileRequest { full_name?: string; phone?: string }

export interface UploadResponse {
  status: boolean;
  message: string;
  document_id: string;
  filename: string;
  total_chunks: number;
  version: number;
  /** The document this upload replaced, when it was uploaded with `replace`. */
  replaced_document_id: string | null;
  /** Pages read from pictures (OCR), where numbers and text can be wrong; 0 for none. */
  scanned_pages: number;
}
/** The `detail` of a 409 from POST /upload. */
export interface DuplicateUploadDetail {
  code: 'duplicate_content' | 'filename_exists';
  message: string;
  existing: { document_id: string; filename: string; version: number; status: 'ready' | 'archived'; total_chunks: number };
}
export interface DocumentActionResponse { status: boolean; message: string; document_id?: string }

/** One row of GET /documents: the company's ready and archived documents, newest first. */
export interface CompanyDocument {
  document_id: string;
  filename: string;
  version: number;
  status: 'ready' | 'archived' | (string & {});
  total_chunks: number;
  uploaded_at: string | null;
  /** Full name of the admin who uploaded it; null when that person has since been removed. */
  uploaded_by: string | null;
  /** Next review date (YYYY-MM-DD), a year after upload unless changed; null for none. */
  review_by: string | null;
  /** When an admin last marked it reviewed, and who (null if never, or they've left). */
  reviewed_at: string | null;
  reviewed_by: string | null;
  /** Off: everyone in the company gets answers from it. On: only `department_ids` (none: only admins and HR). */
  restricted: boolean;
  department_ids: string[];
}

/** GET /documents/{id}/content: the text the assistant reads, in reading order (admins and HR). */
export interface DocumentContent {
  document_id: string;
  filename: string;
  version: number;
  status: CompanyDocument['status'];
  /** `headings` is the path to the section, outermost first; empty for text outside any heading. */
  sections: { headings: string[]; passages: string[] }[];
}

/** Who can get answers from a document (PUT /documents/{id}/access, and uploads). */
export interface DocumentAccess { restricted: boolean; department_ids: string[] }

/** A department (app/routes/departments_route.py), with how many people and live documents it has. */
export interface Department {
  department_id: string;
  name: string;
  members: number;
  documents: number;
  created_at: string | null;
}

/** PUT /documents/{id}/review-date and POST /documents/{id}/reviewed (Pro and Max). */
export interface DocumentReview {
  document_id: string;
  review_by: string | null;
  reviewed_at: string | null;
  reviewed_by: string | null;
}

export type PlanKey = 'free' | 'pro' | 'max';
/** What a plan unlocks beyond its limits (app/plans.py FEATURES). */
export type PlanFeature =
  | 'policy_gaps'
  | 'exports'
  | 'weekly_report'
  | 'review_reminders'
  | 'approved_answers'
  | 'department_documents'
  | 'audit_log'
  | 'sso'
  | 'slack';

/** A plan's limits (app/plans.py). `members: null` is unlimited. */
export interface PlanLimits {
  key: PlanKey;
  name: string;
  questions_per_day: number;
  chunks: number;
  members: number | null;
  features: PlanFeature[];
}

/** GET /company/plan: the company's plan, for HR and admins. */
export interface CompanyPlan {
  plan: PlanKey;
  plan_name: string;
  features: PlanFeature[];
}

/** One question behind a missing-policy suggestion. */
export interface PolicyGapQuestion { conversation_id: string; question: string; asked_at: string }

/** A topic employees asked about that the documents don't answer (GET /analysis/policy-gaps). */
export interface PolicyGap {
  topic: string;
  /** Questions (and distinct people asking) since the topic was last marked handled, in the period. */
  questions: number;
  people: number;
  first_asked: string;
  last_asked: string;
  /** Set when the topic was marked handled before and new questions came in since. */
  handled_at: string | null;
  handled_by: string | null;
  /** Up to five of the newest questions, each wording once. */
  samples: PolicyGapQuestion[];
}

/** A topic marked handled with no new question since. */
export interface HandledPolicyGap { topic: string; questions: number; handled_at: string; handled_by: string | null }

export interface PolicyGapsResponse { days: number | null; gaps: PolicyGap[]; handled: HandledPolicyGap[] }

/** GET /company/usage (app/routes/plan_route.py). */
export interface CompanyUsage {
  plan: PlanKey;
  plan_name: string;
  features: PlanFeature[];
  is_owner: boolean;
  /** Answered questions today; the day starts again at `resets_at` (midnight UTC). */
  questions: { used: number; limit: number; resets_at: string };
  /** Indexed chunks; `used` is null when the vector store couldn't be reached. */
  storage: { used: number | null; limit: number };
  members: { used: number; pending_invitations: number; limit: number | null };
  plans: PlanLimits[];
}

export interface StorageUsage {
  namespace: string;
  used: number;
  remaining: number | null;
  limit: number | null;
  percent: number;
}

/** A file the answer cites, with the sections (heading paths) of the cited parts. */
export interface AnswerSource { document_id: string; filename: string | null; sections: string[] }

export interface ChatResponse {
  answer: string;
  confidence: number;
  sources?: AnswerSource[];
  session_id: string;
  /** This turn's id: pass it when sending the question to HR. */
  conversation_id?: string;
  /** Set when the answer is one HR approved, given as written instead of generated. */
  approved?: ApprovedAnswerRef | null;
}

/** Which approved answer a chat reply is, and when HR last changed it. */
export interface ApprovedAnswerRef { answer_id: string; updated_at: string | null }

/* ---------- HR requests (app/routes/hr_requests_route.py) ---------- */

export type HrRequestStatus = 'open' | 'answered' | 'closed';

export interface HrRequest {
  request_id: string;
  conversation_id: string | null;
  question: string;
  status: HrRequestStatus;
  hr_reply: string | null;
  created_at: string;
  handled_at: string | null;
}

/** A request in the HR queue: who asked, what the assistant had answered, and who handled it. */
export interface HrQueueItem extends HrRequest {
  asker_id: string;
  asker_name: string | null;
  asker_email: string;
  handled_by_name: string | null;
  assistant_answer: string | null;
  assistant_confidence: number | null;
  /** The approved answer made from this request's reply, if there is one. */
  approved_answer_id?: string | null;
}

/** A previous question and its answer, sent so the assistant understands follow-up questions. */
export interface PreviousTurn { question: string; answer: string }

export type ChatStreamEvent =
  | { type: 'delta'; text: string }
  | ({ type: 'done' } & ChatResponse)
  | { type: 'error'; detail: string };

export interface AnalyticsOverview {
  active_users: number;
  total_questions: number;
  avg_confidence: number | null;
  avg_response_time_ms: number | null;
  unresolved_questions: number;
  hr_reviews: number;
}
export interface CountByLabel { label: string; count: number }
export interface DailyCount { date: string; count: number }
export interface CompanyAnalytics {
  overview: AnalyticsOverview;
  sentiment: CountByLabel[];
  topics: CountByLabel[];
  questionsOverTime: DailyCount[];
}
export interface RecentActivity {
  conversation_id: string;
  employee: string;
  role: Role | null;
  /** Null until the turn's background analysis has run. */
  topic: string | null;
  created_at: string;
  question: string;
  answer: string;
  /** 0–1, as shown to the employee; null for older turns. */
  confidence: number | null;
}
/** One row of GET /analysis/flagged. */
export interface FlaggedQuestion extends RecentActivity {
  unresolved: boolean;
  needs_hr_review: boolean;
  missing_document: boolean;
  /** The approved answer written for this question, if there is one. */
  approved_answer_id: string | null;
}
export interface FlaggedData { questions: FlaggedQuestion[]; limit: number | null }
export interface DashboardData extends CompanyAnalytics { recentActivity: RecentActivity[] }

/** GET/PUT /me/notifications: the caller's email choices (admins and HR). */
export interface NotificationSettings {
  /** The language emails are written in: the one they last used the app in. */
  language: 'en' | 'ar';
  weekly_report: boolean;
  review_reminders: boolean;
  /** Whether they can get each email at all: the plan must include it, and reminders are for admins. */
  available: { weekly_report: boolean; review_reminders: boolean };
}

/** GET/PUT /company/report-schedule (admins). */
export interface ReportSchedule {
  /** ISO weekday: 1 = Monday ... 7 = Sunday. */
  report_day: number;
  /** IANA time zone; null means UTC. */
  timezone: string | null;
  send_hour: number;
  next_send_at: string;
}

/** GET /notifications/weekly-report/preview: this week's report as the caller would get it. */
export interface WeeklyReportPreview {
  subject: string;
  html: string;
  first_day: string;
  last_day: string;
}

/* ---------- Approved answers (app/routes/approved_answers_route.py) ---------- */

/** An answer HR wrote once, given as written to every question in `questions` (and close rewordings). */
export interface ApprovedAnswer {
  answer_id: string;
  /** Worked out from the answer; questions must be in the same language. */
  language: 'en' | 'ar';
  answer: string;
  /** Off: kept, but not given to employees. */
  active: boolean;
  questions: string[];
  source_conversation_id: string | null;
  source_request_id: string | null;
  created_at: string;
  updated_at: string;
  /** How many times employees got this answer, and when last. */
  use_count: number;
  last_used_at: string | null;
  /** Names; null once the person has left. */
  created_by: string | null;
  updated_by: string | null;
}

export interface NewApprovedAnswer {
  questions: string[];
  answer: string;
  source_conversation_id?: string | null;
  source_request_id?: string | null;
}

export interface ApprovedAnswerChanges { questions?: string[]; answer?: string; active?: boolean }

/** POST /approved-answers/try: the answer an employee asking the question would get. */
export interface ApprovedAnswerMatch {
  answer_id: string;
  /** exact: one of the approved questions; close: a rewording the check judged to ask the same thing. */
  kind: 'exact' | 'close';
  similarity: number;
  questions: string[];
  answer: string;
}

/** A way to sign in other than a password (GET /auth/sso/providers): Supabase's provider name. */
export type SsoProviderId = 'google' | 'azure';
export interface SsoProvider { id: SsoProviderId; name: string }

/** POST /auth/sso/complete: a session, like /signin; `joined` says how the person just joined, if they did. */
export interface SsoSignInResponse extends SignInResponse { joined: 'invitation' | 'domain' | null }

/** GET/PUT /company/sso: the company's Google and Microsoft sign-in settings (admins, Max plan). */
export interface SsoSettings {
  providers: SsoProvider[];
  sso_required: boolean;
  sso_domain: string | null;
  /** Work domains the admin has signed in with Google or Microsoft at (proof it's theirs). */
  verified_domains: string[];
  plan_allows: boolean;
}

/** GET /company/slack: the Slack workspace the company connected (admins, Max plan). */
export interface SlackStatus {
  /** Whether this server is set up for Slack. */
  available: boolean;
  plan_allows: boolean;
  connection: { team_name: string; connected_at: string } | null;
}

export type AuditArea = 'auth' | 'member' | 'document' | 'department' | 'approved_answer' | 'company' | 'export';

/** One audit log entry (GET /audit-log, admins, Max plan). */
export interface AuditEntry {
  id: string;
  at: string;
  action: string;
  area: AuditArea;
  /** Who did it, as they were then; null for a failed sign-in or Leadger itself. */
  actor: { user_id: string | null; name: string | null; email: string | null; role: Role | null } | null;
  target: { type: string | null; id: string | null; label: string | null } | null;
  details: Record<string, unknown>;
  ip: string | null;
}

export interface AuditPage { entries: AuditEntry[]; next_before: string | null }
export interface AuditActor { user_id: string; name: string | null; email: string | null }
export interface AuditFilters { area?: AuditArea | null; actor?: string | null; days?: number | null }
