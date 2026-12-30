import { useQuery } from '@tanstack/react-query';
import { analyticsApi, approvedAnswersApi, companyApi, departmentsApi, documentsApi, hrRequestsApi, invitationsApi, notificationsApi, peopleApi, planApi, policyGapsApi, slackApi, ssoApi } from './api/services';
import type { PlanFeature } from './api/types';

export const qk = {
  storage: ['storage'] as const,
  documents: ['documents'] as const,
  usage: ['usage'] as const,
  plan: ['plan'] as const,
  policyGaps: ['policy-gaps'] as const,
  notifications: ['notifications'] as const,
  reportSchedule: ['report-schedule'] as const,
  people: ['people'] as const,
  invitations: ['invitations'] as const,
  namespace: ['namespace'] as const,
  analytics: ['analytics'] as const,
  dashboard: ['dashboard'] as const,
  flagged: ['flagged'] as const,
  myHrRequests: ['hr-requests', 'mine'] as const,
  hrQueue: ['hr-requests', 'queue'] as const,
  approvedAnswers: ['approved-answers'] as const,
  departments: ['departments'] as const,
  ssoProviders: ['sso-providers'] as const,
  ssoSettings: ['sso-settings'] as const,
  slack: ['slack'] as const,
  auditLog: ['audit-log'] as const,
  auditActors: ['audit-log', 'actors'] as const,
};

export const useStorage = (enabled = true) =>
  useQuery({ queryKey: qk.storage, queryFn: documentsApi.storage, enabled, staleTime: 60_000, retry: 1 });

export const useDocuments = () => useQuery({ queryKey: qk.documents, queryFn: documentsApi.list, staleTime: 30_000 });

/** A document's text, once `id` is set. A document's text never changes: a new version is a new document. */
export const useDocumentContent = (id: string | undefined) =>
  useQuery({ queryKey: ['document-content', id], queryFn: () => documentsApi.content(id!), enabled: !!id, staleTime: 10 * 60_000, retry: 1 });

export const useUsage = () => useQuery({ queryKey: qk.usage, queryFn: planApi.usage, staleTime: 30_000, retry: 1 });

export const usePlan = () => useQuery({ queryKey: qk.plan, queryFn: planApi.current, staleTime: 5 * 60_000, retry: 1 });

/** Whether the company's plan includes `feature`: undefined while loading (or if it can't be read,
 *  in which case the server still decides). */
export function useHasFeature(feature: PlanFeature): boolean | undefined {
  const plan = usePlan();
  return plan.data ? plan.data.features.includes(feature) : undefined;
}

export const usePolicyGaps = (days: number | null, enabled = true) =>
  useQuery({ queryKey: [...qk.policyGaps, days], queryFn: () => policyGapsApi.list(days), enabled, staleTime: 60_000, retry: 1 });

/** The caller's email choices (admins and HR). */
export const useNotificationSettings = (enabled = true) =>
  useQuery({ queryKey: qk.notifications, queryFn: notificationsApi.settings, enabled, staleTime: 60_000, retry: 1 });

/** When the weekly report goes out (admins, Pro and Max). */
export const useReportSchedule = (enabled = true) =>
  useQuery({ queryKey: qk.reportSchedule, queryFn: notificationsApi.schedule, enabled, staleTime: 60_000, retry: 1 });

export const usePeople = (enabled = true) =>
  useQuery({ queryKey: qk.people, queryFn: peopleApi.list, enabled, staleTime: 30_000 });

export const useMyHrRequests = () => useQuery({ queryKey: qk.myHrRequests, queryFn: hrRequestsApi.mine, staleTime: 15_000 });

/** The whole company queue; the page filters by status locally. Polls so new requests show up. */
export const useHrQueue = (enabled = true) =>
  useQuery({ queryKey: qk.hrQueue, queryFn: () => hrRequestsApi.queue(), enabled, staleTime: 15_000, refetchInterval: 60_000 });

export const useInvitations = () => useQuery({ queryKey: qk.invitations, queryFn: invitationsApi.list, staleTime: 30_000 });

export const useNamespace =(enabled = true) =>
  useQuery({ queryKey: qk.namespace, queryFn: companyApi.namespace, enabled, staleTime: Infinity });

export const useAnalytics = (days: number | null = null) =>
  useQuery({
    queryKey: days === null ? qk.analytics : [...qk.analytics, days],
    queryFn: () => analyticsApi.company(days),
    staleTime: 60_000,
    retry: 1,
  });

export const useDashboard = () => useQuery({ queryKey: qk.dashboard, queryFn: analyticsApi.dashboard, staleTime: 60_000, retry: 1 });

/** The newest questions on one topic; nothing is asked for while `topic` is null (the dashboard has the newest of all). */
export const useRecentQuestions = (topic: string | null) =>
  useQuery({ queryKey: [...qk.dashboard, 'questions', topic], queryFn: () => analyticsApi.recentQuestions(topic!), enabled: topic !== null, staleTime: 60_000, retry: 1 });

export const useFlagged = () => useQuery({ queryKey: qk.flagged, queryFn: analyticsApi.flagged, staleTime: 30_000, retry: 1 });

/** The company's departments (admins). Readable on every plan, so restrictions stay visible after a downgrade. */
export const useDepartments = (enabled = true) =>
  useQuery({ queryKey: qk.departments, queryFn: departmentsApi.list, enabled, staleTime: 30_000, retry: 1 });

/** HR's approved answers (Pro and Max). */
export const useApprovedAnswers = (enabled = true) =>
  useQuery({ queryKey: qk.approvedAnswers, queryFn: approvedAnswersApi.list, enabled, staleTime: 30_000, retry: 1 });

/** Which "Continue with ..." buttons to show (sign-in and invitation pages, signed out). */
export const useSsoProviders = () =>
  useQuery({ queryKey: qk.ssoProviders, queryFn: ssoApi.providers, staleTime: 10 * 60_000, retry: 1 });

/** The company's Google and Microsoft sign-in settings (admins). */
export const useSlack = () => useQuery({ queryKey: qk.slack, queryFn: slackApi.status, staleTime: 60_000, retry: 1 });

export const useSsoSettings = (enabled = true) =>
  useQuery({ queryKey: qk.ssoSettings, queryFn: ssoApi.settings, enabled, staleTime: 60_000, retry: 1 });
