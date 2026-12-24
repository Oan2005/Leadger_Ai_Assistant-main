import { useQuery } from '@tanstack/react-query';
import { analyticsApi, companyApi, documentsApi, hrRequestsApi, invitationsApi, peopleApi, planApi } from './api/services';

export const qk = {
  storage: ['storage'] as const,
  documents: ['documents'] as const,
  usage: ['usage'] as const,
  people: ['people'] as const,
  invitations: ['invitations'] as const,
  namespace: ['namespace'] as const,
  analytics: ['analytics'] as const,
  dashboard: ['dashboard'] as const,
  flagged: ['flagged'] as const,
  myHrRequests: ['hr-requests', 'mine'] as const,
  hrQueue: ['hr-requests', 'queue'] as const,
};

export const useStorage = (enabled = true) =>
  useQuery({ queryKey: qk.storage, queryFn: documentsApi.storage, enabled, staleTime: 60_000, retry: 1 });

export const useDocuments = () => useQuery({ queryKey: qk.documents, queryFn: documentsApi.list, staleTime: 30_000 });

export const useUsage = () => useQuery({ queryKey: qk.usage, queryFn: planApi.usage, staleTime: 30_000, retry: 1 });

export const usePeople = (enabled = true) =>
  useQuery({ queryKey: qk.people, queryFn: peopleApi.list, enabled, staleTime: 30_000 });

export const useMyHrRequests = () => useQuery({ queryKey: qk.myHrRequests, queryFn: hrRequestsApi.mine, staleTime: 15_000 });

/** The whole company queue; the page filters by status locally. Polls so new requests show up. */
export const useHrQueue = (enabled = true) =>
  useQuery({ queryKey: qk.hrQueue, queryFn: () => hrRequestsApi.queue(), enabled, staleTime: 15_000, refetchInterval: 60_000 });

export const useInvitations = () => useQuery({ queryKey: qk.invitations, queryFn: invitationsApi.list, staleTime: 30_000 });

export const useNamespace =(enabled = true) =>
  useQuery({ queryKey: qk.namespace, queryFn: companyApi.namespace, enabled, staleTime: Infinity });

export const useAnalytics = () => useQuery({ queryKey: qk.analytics, queryFn: analyticsApi.company, staleTime: 60_000, retry: 1 });

export const useDashboard = () => useQuery({ queryKey: qk.dashboard, queryFn: analyticsApi.dashboard, staleTime: 60_000, retry: 1 });

export const useFlagged = () => useQuery({ queryKey: qk.flagged, queryFn: analyticsApi.flagged, staleTime: 30_000, retry: 1 });
