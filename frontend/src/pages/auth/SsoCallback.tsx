import { t } from '@/lib/i18n';
import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ShieldAlert } from 'lucide-react';
import { AuthLayout } from '@/components/layout/AuthLayout';
import { ButtonLink } from '@/components/ui/Button';
import { Spinner } from '@/components/ui/Spinner';
import { errorMessage } from '@/lib/api/client';
import { useAuth } from '@/lib/auth/AuthProvider';
import { takePendingSsoSignIn } from '@/lib/auth/sso';
import { homePath, normalizeRole } from '@/lib/roles';

// A code works once. React runs effects twice in development, so each code is only sent once per page load.
const sent = new Map<string, Promise<unknown>>();

/** Where Google or Microsoft sends people back to (APP_BASE_URL/auth/callback): finishes the sign-in. */
export default function SsoCallback() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const { signInWithSso } = useAuth();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const code = params.get('code');
    // Supabase reports a refusal (for example an unconfirmed Microsoft email) as error_description.
    const providerError = params.get('error_description') || params.get('error');
    if (!code) {
      setError(providerError ? t('Google or Microsoft didn’t sign you in: {reason}', { reason: providerError }) : t('This sign-in link is incomplete. Please try again.'));
      return;
    }
    let run = sent.get(code);
    if (!run) {
      const pending = takePendingSsoSignIn();
      run = pending
        ? signInWithSso(code, pending.verifier).then((user) => ({ user, next: pending.next }))
        : Promise.reject(new Error(/* i18n */ 'This sign-in was started in another tab or has expired. Please try again.'));
      sent.set(code, run);
    }
    let active = true;
    run.then(
      (result) => {
        if (!active) return;
        const { user, next } = result as { user: { role: string }; next?: string };
        navigate(next && next.startsWith('/') && !next.startsWith('//') ? next : homePath(normalizeRole(user.role)), { replace: true });
      },
      (err) => active && setError(errorMessage(err)),
    );
    return () => {
      active = false;
    };
  }, [params, navigate, signInWithSso]);

  return (
    <AuthLayout>
      {error ? (
        <div className="text-center">
          <div className="mx-auto mb-5 flex h-12 w-12 items-center justify-center rounded-full bg-danger-soft text-danger">
            <ShieldAlert className="h-6 w-6" aria-hidden />
          </div>
          <h1 className="text-[28px] text-ink">{t('You’re not signed in')}</h1>
          <p className="mt-3 text-[14.5px] text-ink-2" role="alert">
            {error}
          </p>
          <ButtonLink to="/sign-in" variant="secondary" className="mt-8">
            {t('Back to sign in')}
          </ButtonLink>
        </div>
      ) : (
        <div className="flex flex-col items-center gap-4 text-ink-3">
          <Spinner className="h-6 w-6 text-primary" />
          <p className="eyebrow">{t('Signing you in…')}</p>
        </div>
      )}
    </AuthLayout>
  );
}
