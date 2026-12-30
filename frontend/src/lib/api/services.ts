import { api, ApiError, downloadFile, streamEvents, uploadFile } from './client';
import { toAnalytics, toDashboard, toFlagged, toMembers, toQuestions, toStorage } from './normalize';
import type {
  AuditActor,
  AuditFilters,
  AuditPage,
  SsoProvider,
  SsoSettings,
  SsoSignInResponse,
  SlackStatus,
  ApprovedAnswer,
  ApprovedAnswerChanges,
  ApprovedAnswerMatch,
  NewApprovedAnswer,
  ChatResponse,
  CompanyDocument,
  CompanyPlan,
  CompanyUsage,
  Department,
  DocumentAccess,
  DocumentContent,
  DocumentReview,
  NotificationSettings,
  ReportSchedule,
  WeeklyReportPreview,
  PolicyGapsResponse,
  HrQueueItem,
  HrRequest,
  HrRequestStatus,
  PreviousTurn,
  ChatStreamEvent,
  CurrentUser,
  DocumentActionResponse,
  InvitationListResponse,
  InvitationValidation,
  InvitedSignupRequest,
  InvitedSignupResponse,
  InviteRequest,
  InviteResponse,
  RevokeInvitationResponse,
  SignInRequest,
  SignInResponse,
  SignUpRequest,
  SignUpResponse,
  UpdateMemberRequest,
  UpdateProfileRequest,
  UploadResponse,
} from './types';

export const authApi = {
  signIn: (body: SignInRequest) => api<SignInResponse>('/signin', { method: 'POST', json: body, auth: false }),
  registerCompany: (body: SignUpRequest) => api<SignUpResponse>('/signup', { method: 'POST', json: body, auth: false }),
  logout: () => api<{ success: boolean }>('/logout', { method: 'POST' }),
  me: () => api<CurrentUser | null>('/company/users/me', { method: 'POST' }),
  validateInvitation: (token: string) =>
    api<InvitationValidation>('/company/invite/validate', { query: { token }, auth: false }),
  acceptInvitation: (body: InvitedSignupRequest) =>
    api<InvitedSignupResponse>('/signup/invited', { method: 'POST', json: body, auth: false }),
  /** Always succeeds for a well-formed email, whether or not it has an account. */
  forgotPassword: (email: string) =>
    api<{ success: boolean; message: string }>('/password/forgot', { method: 'POST', json: { email }, auth: false }),
  /** `token` is the `token` query parameter of the emailed link. */
  resetPassword: (token: string, password: string) =>
    api<{ success: boolean; message: string }>('/password/reset', {
      method: 'POST',
      json: { token_hash: token, password },
      auth: false,
    }),
};

export const peopleApi = {
  list: async () => toMembers(await api<unknown>('/company/users')),
  invite: (body: InviteRequest) => api<InviteResponse>('/admin/invite', { method: 'POST', json: body }),
  /** Issues a fresh invitation for an email whose previous invitation was never accepted. */
  reinvite: (body: InviteRequest) => api<InviteResponse>('/company/users/invite_user', { method: 'POST', json: body }),
  update: (userId: string, body: UpdateMemberRequest) =>
    api<UpdateMemberRequest>(`/admin/employee/${encodeURIComponent(userId)}`, { method: 'PATCH', json: body }),
  remove: async (userId: string) => {
    const res = await api<{ success: boolean; error?: string }>(`/company/users/${encodeURIComponent(userId)}`, {
      method: 'DELETE',
    });
    if (!res?.success) throw new ApiError(500, res?.error || /* i18n */ 'The user could not be removed.');
    return res;
  },
  /** Replaces the member's departments (Max plan). Takes effect on their next question. */
  setDepartments: async (userId: string, departmentIds: string[]) =>
    (
      await api<{ user_id: string; department_ids: string[] }>(`/company/users/${encodeURIComponent(userId)}/departments`, {
        method: 'PUT',
        json: { department_ids: departmentIds },
      })
    ).department_ids,
  updateOwnProfile: (userId: string, body: UpdateProfileRequest) =>
    api<{ success: boolean; message: string }>(`/employee/${encodeURIComponent(userId)}`, { method: 'PATCH', json: body }),
};

export const invitationsApi = {
  /** Every invitation the signed-in admin's company has sent, newest first. */
  list: async () => (await api<InvitationListResponse>('/admin/invitations')).invitations,
  /** Disables a pending invitation's link on the server; resolves with the updated invitation. */
  revoke: async (id: string) =>
    (await api<RevokeInvitationResponse>(`/admin/invitations/${encodeURIComponent(id)}/revoke`, { method: 'POST' })).invitation,
};

export const companyApi = {
  namespace: async () => {
    const res = await api<unknown>('/company/company_id');
    if (typeof res !== 'string') throw new ApiError(500, /* i18n */ 'Workspace details are unavailable.');
    return res;
  },
  rename: async (name: string) => {
    const res = await api<unknown>(`/company/company_id/${encodeURIComponent(name)}`, { method: 'PATCH' });
    const ok = res as { success?: boolean; company_name?: string } | null;
    if (!ok?.success || !ok.company_name) throw new ApiError(500, /* i18n */ 'The company name could not be updated.');
    return ok.company_name;
  },
  remove: async () => {
    const res = await api<unknown>('/delete_company', { method: 'DELETE' });
    const msg = (res as { message?: unknown } | null)?.message;
    if (typeof msg !== 'string') throw new ApiError(500, /* i18n */ 'The workspace could not be deleted.');
    return msg;
  },
};

export const documentsApi = {
  /** `replace` makes the file the next version of the company's document with the same name.
   *  `access` restricts it from the start (Max plan); a replacement without it keeps the old version's access. */
  upload: (file: File, onProgress: (f: number) => void, replace = false, access?: DocumentAccess) => {
    const params = new URLSearchParams();
    if (replace) params.set('replace', 'true');
    if (access?.restricted) {
      params.set('restricted', 'true');
      if (access.department_ids.length) params.set('departments', access.department_ids.join(','));
    }
    const query = params.toString();
    return uploadFile<UploadResponse>(query ? `/upload?${query}` : '/upload', file, onProgress);
  },
  /** Who can get answers from the document. Restricting needs the Max plan; opening it to everyone works on any plan. */
  setAccess: (id: string, access: DocumentAccess) =>
    api<DocumentAccess & { document_id: string }>(`/documents/${encodeURIComponent(id)}/access`, { method: 'PUT', json: access }),
  archive: (id: string) => api<DocumentActionResponse>(`/archive/${encodeURIComponent(id)}`, { method: 'POST' }),
  unarchive: (id: string) => api<DocumentActionResponse>(`/unarchive/${encodeURIComponent(id)}`, { method: 'POST' }),
  remove: (id: string) => api<DocumentActionResponse>(`/delete/${encodeURIComponent(id)}`, { method: 'POST' }),
  storage: async () => toStorage(await api<unknown>('/namespace/stats/')),
  /** The company's ready and archived documents, newest first. */
  list: async () => (await api<{ documents: CompanyDocument[] }>('/documents')).documents,
  /** The text the assistant reads from a document. Admins and HR. */
  content: (id: string) => api<DocumentContent>(`/documents/${encodeURIComponent(id)}/content`),
  /** Sets (or with null clears) the next review date, YYYY-MM-DD. Pro and Max. */
  setReviewDate: (id: string, reviewBy: string | null) =>
    api<DocumentReview>(`/documents/${encodeURIComponent(id)}/review-date`, { method: 'PUT', json: { review_by: reviewBy } }),
  /** Records a review today; the next one is due `months` from now (null: no next date). */
  markReviewed: (id: string, months: number | null) =>
    api<DocumentReview>(`/documents/${encodeURIComponent(id)}/reviewed`, { method: 'POST', json: { next_review_months: months } }),
};

/** Departments, for documents only some people can see (managing them needs the Max plan). */
export const departmentsApi = {
  list: async () => (await api<{ departments: Department[] }>('/departments')).departments,
  create: async (name: string) => (await api<{ department: Department }>('/departments', { method: 'POST', json: { name } })).department,
  rename: async (id: string, name: string) =>
    (await api<{ department: Department }>(`/departments/${encodeURIComponent(id)}`, { method: 'PUT', json: { name } })).department,
  /** Resolves with how many documents it was the last department of: they are now visible to admins and HR only. */
  remove: async (id: string) =>
    (await api<{ deleted: boolean; documents_admin_only: number }>(`/departments/${encodeURIComponent(id)}`, { method: 'DELETE' }))
      .documents_admin_only,
};

export const planApi = {
  /** The company's plan, today's questions, storage and members against its limits (admins). */
  usage: () => api<CompanyUsage>('/company/usage'),
  /** The company's plan and the features it includes (HR and admins). */
  current: () => api<CompanyPlan>('/company/plan'),
};

/** Missing-policy suggestions (Pro and Max). `days: null` is all time. */
export const policyGapsApi = {
  list: (days: number | null) => api<PolicyGapsResponse>('/analysis/policy-gaps', { query: { days } }),
  markHandled: (topic: string) =>
    api<{ topic: string; handled_at: string }>(`/analysis/policy-gaps/${encodeURIComponent(topic)}/handled`, { method: 'POST' }),
  reopen: (topic: string) =>
    api<{ topic: string; reopened: boolean }>(`/analysis/policy-gaps/${encodeURIComponent(topic)}/handled`, { method: 'DELETE' }),
};

/** The weekly HR report and document review reminder emails (Pro and Max). */
export const notificationsApi = {
  settings: () => api<NotificationSettings>('/me/notifications'),
  update: (changes: Partial<Pick<NotificationSettings, 'language' | 'weekly_report' | 'review_reminders'>>) =>
    api<NotificationSettings>('/me/notifications', { method: 'PUT', json: changes }),
  schedule: () => api<ReportSchedule>('/company/report-schedule'),
  saveSchedule: (body: { report_day: number; timezone: string | null }) =>
    api<ReportSchedule>('/company/report-schedule', { method: 'PUT', json: body }),
  preview: (lang?: 'en' | 'ar') => api<WeeklyReportPreview>('/notifications/weekly-report/preview', { query: { lang } }),
  sendTest: (lang?: 'en' | 'ar') => api<{ sent_to: string }>('/notifications/weekly-report/test', { method: 'POST', json: { lang } }),
};

export type ExportKind = 'questions' | 'policy-gaps' | 'hr-requests' | 'people';

/** CSV downloads (Pro and Max); the browser saves them under the server's file name. */
export const exportsApi = {
  csv: (kind: ExportKind, query: { days?: number | null; filter?: 'all' | 'flagged' | 'missing' } = {}) =>
    downloadFile(`/exports/${kind}.csv`, query),
};

export const assistantApi = {
  /** Streams the answer: onDelta receives text as it is generated; resolves with the final answer, confidence and cited sources. */
  askStream: async (
    question: string,
    sessionId: string | null | undefined,
    history: PreviousTurn[],
    onDelta: (text: string) => void,
  ) => {
    const outcome: { result?: ChatResponse; error?: string } = {};
    await streamEvents<ChatStreamEvent>(
      '/employee/question/stream',
      { method: 'POST', query: { question, session_id: sessionId ?? undefined }, json: history.length ? { history } : undefined },
      (event) => {
        if (event.type === 'delta') onDelta(event.text);
        else if (event.type === 'done')
          outcome.result = {
            answer: event.answer,
            confidence: event.confidence,
            sources: event.sources ?? [],
            session_id: event.session_id,
            conversation_id: event.conversation_id,
            approved: event.approved ?? null,
          };
        else outcome.error = event.detail;
      },
    );
    if (outcome.error) throw new ApiError(500, outcome.error);
    if (!outcome.result) throw new ApiError(0, /* i18n */ 'The answer was cut off before it finished. Please try again.');
    return outcome.result;
  },
};

export const hrRequestsApi = {
  /** Sends a question to the company's HR. Sending the same chat turn twice returns the first request. */
  file: async (question: string, conversationId?: string) =>
    (
      await api<{ request: HrRequest; created: boolean }>('/hr-requests', {
        method: 'POST',
        json: { question, conversation_id: conversationId ?? null },
      })
    ).request,
  /** The signed-in user's own requests, newest first. */
  mine: async () => (await api<{ requests: HrRequest[] }>('/hr-requests/mine')).requests,
  /** HR and admins: the company's queue, open requests first. */
  queue: async (status?: HrRequestStatus) =>
    api<{ requests: HrQueueItem[]; open_count: number }>('/hr-requests', { query: { status } }),
  reply: async (id: string, reply: string) =>
    (await api<{ request: HrRequest }>(`/hr-requests/${encodeURIComponent(id)}/reply`, { method: 'POST', json: { reply } })).request,
  close: async (id: string) =>
    (await api<{ request: HrRequest }>(`/hr-requests/${encodeURIComponent(id)}/close`, { method: 'POST' })).request,
};

export const analyticsApi = {
  /** `days`: only the last N days; omitted or null for all time. */
  company: async (days?: number | null) => toAnalytics(await api<unknown>('/analysis', { query: { days } })),
  dashboard: async () => toDashboard(await api<unknown>('/analysis_dashboard', { method: 'POST' })),
  /** The ten newest questions on one topic. */
  recentQuestions: async (topic: string) => toQuestions(await api<unknown>('/analysis/questions', { query: { topic } })),
  /** Unresolved questions and those flagged for HR review, newest first. */
  flagged: async () => toFlagged(await api<unknown>('/analysis/flagged')),
};

/** HR's approved answers (Pro and Max). */
export const approvedAnswersApi = {
  list: async () => (await api<{ answers: ApprovedAnswer[] }>('/approved-answers')).answers,
  create: async (body: NewApprovedAnswer) =>
    (await api<{ answer: ApprovedAnswer }>('/approved-answers', { method: 'POST', json: body })).answer,
  update: async (id: string, changes: ApprovedAnswerChanges) =>
    (await api<{ answer: ApprovedAnswer }>(`/approved-answers/${encodeURIComponent(id)}`, { method: 'PUT', json: changes })).answer,
  remove: (id: string) => api<{ deleted: boolean }>(`/approved-answers/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /** Which approved answer an employee asking `question` would get; null when the assistant would answer itself. */
  try: async (question: string) =>
    (await api<{ match: ApprovedAnswerMatch | null }>('/approved-answers/try', { method: 'POST', json: { question } })).match,
};

/** Google and Microsoft sign-in (app/auth/sso.py). */
export const ssoApi = {
  providers: async () => (await api<{ providers: SsoProvider[] }>('/auth/sso/providers', { auth: false })).providers,
  /** The provider's sign-in address; the browser goes there next. */
  start: (provider: string, codeChallenge: string) =>
    api<{ url: string }>('/auth/sso/start', { method: 'POST', json: { provider, code_challenge: codeChallenge }, auth: false }),
  complete: (code: string, codeVerifier: string) =>
    api<SsoSignInResponse>('/auth/sso/complete', { method: 'POST', json: { code, code_verifier: codeVerifier }, auth: false }),
  settings: () => api<SsoSettings>('/company/sso'),
  save: (body: { sso_required: boolean; sso_domain: string | null }) => api<SsoSettings>('/company/sso', { method: 'PUT', json: body }),
};

/** Asking from Slack (app/routes/slack_route.py). */
export const slackApi = {
  status: () => api<SlackStatus>('/company/slack'),
  /** Slack's approval page; the browser goes there next. */
  connect: () => api<{ url: string }>('/company/slack/connect', { method: 'POST' }),
  complete: (code: string, state: string) => api<SlackStatus>('/company/slack/complete', { method: 'POST', json: { code, state } }),
  disconnect: () => api<SlackStatus>('/company/slack', { method: 'DELETE' }),
};

const auditQuery = (f: AuditFilters) => ({ area: f.area ?? undefined, actor: f.actor ?? undefined, days: f.days ?? undefined });

/** The audit log (admins, Max plan). */
export const auditApi = {
  list: (filters: AuditFilters, before?: string | null) =>
    api<AuditPage>('/audit-log', { query: { ...auditQuery(filters), before: before ?? undefined } }),
  actors: async () => (await api<{ actors: AuditActor[] }>('/audit-log/actors')).actors,
  csv: (filters: AuditFilters) => downloadFile('/exports/audit-log.csv', auditQuery(filters)),
};
