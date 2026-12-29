import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError } from '@/lib/api/client';
import { authApi, ssoApi } from '@/lib/api/services';
import type { CurrentUser, SignInResponse } from '@/lib/api/types';
import { normalizeRole } from '@/lib/roles';
import type { KnownRole } from '@/lib/api/types';
import { tokenStore } from './tokens';

type Status = 'loading' | 'authenticated' | 'anonymous' | 'error';

interface AuthContextValue {
  status: Status;
  user: CurrentUser | null;
  role: KnownRole;
  error: string | null;
  /** Set when the session ended on its own (expired refresh token); shown on the sign-in page. */
  sessionNotice: string | null;
  signIn: (email: string, password: string) => Promise<CurrentUser>;
  /** Finishes a Google or Microsoft sign-in (lib/auth/sso.ts) with the code the provider sent back. */
  signInWithSso: (code: string, codeVerifier: string) => Promise<CurrentUser>;
  signOut: () => Promise<void>;
  endLocalSession: (notice?: string) => void;
  retry: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);
export const ME_KEY = ['me'] as const;

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const [hasSession, setHasSession] = useState(() => !!tokenStore.get());
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);

  const me = useQuery({
    queryKey: ME_KEY,
    queryFn: authApi.me,
    enabled: hasSession,
    staleTime: 5 * 60_000,
    retry: (count, err) => err instanceof ApiError && err.status === 0 && count < 2,
  });

  const endLocalSession = useCallback(
    (notice?: string) => {
      tokenStore.clear();
      setHasSession(false);
      setSessionNotice(notice ?? null);
      qc.clear();
    },
    [qc],
  );

  useEffect(
    () => tokenStore.onExpired((notice) => endLocalSession(notice ?? /* i18n */ 'Your session expired. Please sign in again.')),
    [endLocalSession],
  );

  // Signed into Supabase but no application user row (e.g. the account was removed).
  useEffect(() => {
    if (hasSession && me.isSuccess && !me.data) endLocalSession(/* i18n */ 'Your account is no longer available in this workspace.');
  }, [hasSession, me.isSuccess, me.data, endLocalSession]);

  const startSession = useCallback(
    async (res: SignInResponse) => {
      tokenStore.set({ access_token: res.access_token, refresh_token: res.refresh_token, user_id: res.user_id });
      try {
        const user = await authApi.me();
        if (!user) throw new ApiError(403, /* i18n */ 'Your account is not available in any workspace.');
        qc.setQueryData(ME_KEY, user);
        setSessionNotice(null);
        setHasSession(true);
        return user;
      } catch (err) {
        tokenStore.clear();
        throw err;
      }
    },
    [qc],
  );

  const signIn = useCallback(
    async (email: string, password: string) => startSession(await authApi.signIn({ email, password })),
    [startSession],
  );

  const signInWithSso = useCallback(
    async (code: string, codeVerifier: string) => startSession(await ssoApi.complete(code, codeVerifier)),
    [startSession],
  );

  const signOut = useCallback(async () => {
    try {
      await authApi.logout();
    } catch {
      /* the local session is cleared regardless */
    }
    endLocalSession();
  }, [endLocalSession]);

  const value = useMemo<AuthContextValue>(() => {
    let status: Status = 'anonymous';
    if (hasSession) {
      if (me.isPending) status = 'loading';
      else if (me.isError) status = 'error';
      else if (me.data) status = 'authenticated';
      else status = 'loading';
    }
    return {
      status,
      user: me.data ?? null,
      role: normalizeRole(me.data?.role),
      error: me.error ? (me.error as Error).message : null,
      sessionNotice,
      signIn,
      signInWithSso,
      signOut,
      endLocalSession,
      retry: () => void me.refetch(),
    };
  }, [hasSession, me, sessionNotice, signIn, signInWithSso, signOut, endLocalSession]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider');
  return ctx;
}

/** For pages behind RequireAuth, where the user is guaranteed. */
export function useCurrentUser() {
  const { user, role } = useAuth();
  if (!user) throw new Error('useCurrentUser used outside an authenticated route');
  return { user, role };
}
