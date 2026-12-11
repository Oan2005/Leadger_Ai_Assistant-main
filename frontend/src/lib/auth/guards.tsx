import { t } from '@/lib/i18n';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { CloudOff, ShieldOff } from 'lucide-react';
import { FullPageLoader } from '@/components/ui/Spinner';
import { Button, ButtonLink } from '@/components/ui/Button';
import { homePath } from '@/lib/roles';
import type { KnownRole } from '@/lib/api/types';
import { useAuth } from './AuthProvider';

export function RequireAuth() {
  const { status, error, retry, signOut } = useAuth();
  const location = useLocation();

  if (status === 'loading') return <FullPageLoader />;
  if (status === 'anonymous') return <Navigate to="/sign-in" replace state={{ from: location.pathname + location.search }} />;
  if (status === 'error') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-canvas px-4">
        <div className="card w-full max-w-md p-8 text-center">
          <CloudOff className="mx-auto h-8 w-8 text-ink-3" aria-hidden />
          <h1 className="mt-4 text-xl">{t('We couldn’t load your workspace')}</h1>
          <p className="mt-2 text-[14px] text-ink-3">{error}</p>
          <div className="mt-6 flex justify-center gap-2">
            <Button variant="secondary" onClick={() => void signOut()}>
              {t('Sign out')}
            </Button>
            <Button onClick={retry}>{t('Try again')}</Button>
          </div>
        </div>
      </div>
    );
  }
  return <Outlet />;
}

export function RequireRole({ roles }: { roles: KnownRole[] }) {
  const { role } = useAuth();
  if (roles.includes(role)) return <Outlet />;
  return (
    <div className="mx-auto max-w-md py-24 text-center">
      <ShieldOff className="mx-auto h-8 w-8 text-ink-3" aria-hidden />
      <h1 className="mt-4 text-2xl">{t('This area isn’t available to you')}</h1>
      <p className="mt-2 text-[14px] text-ink-3">{t('Your role doesn’t include access to this page. Ask a workspace administrator if you think this is a mistake.')}</p>
      <ButtonLink to={homePath(role)} className="mt-6">
        {t('Go to your home')}
      </ButtonLink>
    </div>
  );
}

export function PublicOnly() {
  const { status, role } = useAuth();
  if (status === 'loading') return <FullPageLoader />;
  if (status === 'authenticated') return <Navigate to={homePath(role)} replace />;
  return <Outlet />;
}

export function HomeRedirect() {
  const { role } = useAuth();
  return <Navigate to={homePath(role)} replace />;
}
