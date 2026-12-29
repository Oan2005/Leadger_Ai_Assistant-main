import { t } from '@/lib/i18n';
import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { CircleSlash, Link2Off } from 'lucide-react';
import { AuthHeading, AuthLayout } from '@/components/layout/AuthLayout';
import { Button, ButtonLink } from '@/components/ui/Button';
import { Field, Input, PasswordInput } from '@/components/ui/Field';
import { Alert } from '@/components/ui/Feedback';
import { Badge } from '@/components/ui/Badge';
import { Spinner } from '@/components/ui/Spinner';
import { SsoButtons } from '@/components/auth/SsoButtons';
import { authApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import { useAuth } from '@/lib/auth/AuthProvider';
import { homePath, normalizeRole, roleDescription, roleLabel } from '@/lib/roles';
import { hasErrors, passwordError, required, type Errors } from '@/lib/validation';

function Problem({ title, message }: { title: string; message: string }) {
  return (
    <AuthLayout>
      <div className="text-center">
        <div className="mx-auto mb-5 flex h-12 w-12 items-center justify-center rounded-full bg-danger-soft text-danger">
          <Link2Off className="h-6 w-6" aria-hidden />
        </div>
        <h1 className="text-[28px] text-ink">{title}</h1>
        <p className="mt-3 text-[14.5px] text-ink-2">{message}</p>
        <p className="mt-2 text-[13.5px] text-ink-3">{t('Ask your workspace administrator to send you a new invitation.')}</p>
        <ButtonLink to="/sign-in" variant="secondary" className="mt-8">
          {t('Go to sign in')}
        </ButtonLink>
      </div>
    </AuthLayout>
  );
}

export default function AcceptInvite() {
  const [params] = useSearchParams();
  const token = params.get('token') ?? '';
  const navigate = useNavigate();
  const { status, user, signIn, signOut } = useAuth();

  const invitation = useQuery({
    queryKey: ['invitation', token],
    queryFn: () => authApi.validateInvitation(token),
    enabled: !!token,
    retry: false,
    staleTime: Infinity,
  });

  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [errors, setErrors] = useState<Errors<'name' | 'password' | 'confirm'>>({});
  const [serverError, setServerError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!token) return <Problem title={t('This link is incomplete')} message={t('The invitation link is missing its token. Open the link exactly as it appears in your email.')} />;

  if (invitation.isPending) {
    return (
      <AuthLayout>
        <div className="flex flex-col items-center gap-4 text-ink-3">
          <Spinner className="h-6 w-6 text-primary" />
          <p className="eyebrow">{t('Checking your invitation…')}</p>
        </div>
      </AuthLayout>
    );
  }

  if (invitation.isError) return <Problem title={t('This invitation can’t be used')} message={errorMessage(invitation.error)} />;

  const invite = invitation.data;
  const role = normalizeRole(invite.role);
  // Max plan: the invitation can be accepted with Google or Microsoft, and the workspace may allow nothing else.
  const ssoAvailable = invite.sso?.available === true;
  const ssoOnly = invite.sso?.required === true;

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const next = {
      name: required(name, /* i18n */ 'your full name'),
      password: passwordError(password),
      confirm: confirm !== password ? t('Passwords don’t match.') : undefined,
    };
    setErrors(next);
    if (hasErrors(next)) return;

    setBusy(true);
    setServerError(null);
    let created = false;
    try {
      await authApi.acceptInvitation({ token, password, full_name: name.trim() });
      created = true;
      const u = await signIn(invite.email, password);
      navigate(homePath(normalizeRole(u.role)), { replace: true });
    } catch (err) {
      if (created) {
        navigate('/sign-in', { replace: true, state: { email: invite.email, notice: t('Your account is ready. Sign in to continue.') } });
      } else {
        setServerError(errorMessage(err));
        setBusy(false);
      }
    }
  }

  return (
    <AuthLayout>
      <AuthHeading eyebrow={t('You’re invited')} title={t('Join your team on Leadger')} description={t('Create your account to start asking questions about company policies.')} />

      {status === 'authenticated' && user && (
        <Alert
          tone="warn"
          className="mb-6"
          title={t('You’re signed in as {email}', { email: user.email })}
          action={
            <Button size="sm" variant="secondary" onClick={() => void signOut()}>
              {t('Sign out')}
            </Button>
          }
        >
          {t('Sign out first to accept this invitation with a new account.')}
        </Alert>
      )}

      <div className="mb-6 rounded-lg border border-line bg-surface p-4">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="eyebrow">{t('Invitation for')}</p>
            <p className="mt-1 truncate font-medium text-ink">{invite.email}</p>
          </div>
          <Badge tone={role === 'admin' ? 'primary' : role === 'hr' ? 'violet' : 'accent'} dot>
            {roleLabel(role)}
          </Badge>
        </div>
        <p className="mt-2 text-[13px] text-ink-3">{roleDescription(role)}</p>
      </div>

      {serverError && <Alert tone="error" className="mb-4">{serverError}</Alert>}

      {ssoAvailable && status !== 'authenticated' && (
        <div className="mb-5 space-y-3">
          {ssoOnly && (
            <p className="text-[13.5px] text-ink-2">
              {t('Your workspace signs in with Google or Microsoft. Use the account for {email}.', { email: invite.email })}
            </p>
          )}
          <SsoButtons invite alone={ssoOnly} onError={setServerError} />
        </div>
      )}

      {!(ssoAvailable && ssoOnly) && (
      <form onSubmit={onSubmit} noValidate className="space-y-4">
        <Field label={t('Full name')} error={errors.name}>
          {(p) => <Input {...p} autoComplete="name" autoFocus value={name} onChange={(e) => setName(e.target.value)} />}
        </Field>
        <Field label={t('Create a password')} error={errors.password} hint={!errors.password ? t('At least 8 characters.') : undefined}>
          {(p) => <PasswordInput {...p} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />}
        </Field>
        <Field label={t('Confirm password')} error={errors.confirm}>
          {(p) => <PasswordInput {...p} autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} />}
        </Field>
        <Button type="submit" size="lg" className="!mt-6 w-full" loading={busy} disabled={status === 'authenticated'}>
          {busy ? t('Creating your account…') : t('Create account')}
        </Button>
      </form>
      )}

      <p className="mt-8 flex items-center gap-2 border-t border-line pt-6 text-[13px] text-ink-3">
        <CircleSlash className="h-3.5 w-3.5" aria-hidden />
        {t('Invitations expire 24 hours after they’re sent.')}{' '}
        <Link to="/sign-in" className="ms-auto font-medium text-primary underline-offset-4 hover:underline">
          {t('Sign in')}
        </Link>
      </p>
    </AuthLayout>
  );
}
