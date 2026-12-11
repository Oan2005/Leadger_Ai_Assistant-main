import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { KeyRound } from 'lucide-react';
import { AuthHeading, AuthLayout } from '@/components/layout/AuthLayout';
import { Button, ButtonLink } from '@/components/ui/Button';
import { Field, PasswordInput } from '@/components/ui/Field';
import { Alert } from '@/components/ui/Feedback';
import { authApi } from '@/lib/api/services';
import { ApiError, errorMessage } from '@/lib/api/client';
import { t } from '@/lib/i18n';
import { hasErrors, passwordError, type Errors } from '@/lib/validation';

/** Opened from the password reset email: /reset-password?token=… (see app/auth/password_reset.py). */
export default function ResetPassword() {
  const [params] = useSearchParams();
  const token = params.get('token') ?? '';
  const navigate = useNavigate();
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [errors, setErrors] = useState<Errors<'password' | 'confirm'>>({});
  const [serverError, setServerError] = useState<string | null>(null);
  const [linkExpired, setLinkExpired] = useState(false);
  const [busy, setBusy] = useState(false);

  if (!token || linkExpired) {
    return (
      <AuthLayout>
        <AuthHeading
          title={linkExpired ? t('This link has expired') : t('This link is incomplete')}
          description={t('Reset links work once and expire after 1 hour. Request a new one to choose a password.')}
        />
        <ButtonLink to="/forgot-password" size="lg" className="w-full">
          {t('Send a new link')}
        </ButtonLink>
      </AuthLayout>
    );
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const next = {
      password: passwordError(password),
      confirm: confirm === password ? undefined : t('Passwords don’t match.'),
    };
    setErrors(next);
    if (hasErrors(next)) return;
    setBusy(true);
    setServerError(null);
    try {
      await authApi.resetPassword(token, password);
      navigate('/sign-in', { replace: true, state: { notice: /* i18n */ 'Your password has been changed. Sign in with the new one.' } });
    } catch (err) {
      if (err instanceof ApiError && err.status === 400 && /expired|invalid/i.test(err.message)) setLinkExpired(true);
      else setServerError(errorMessage(err));
      setBusy(false);
    }
  }

  return (
    <AuthLayout>
      <div className="mb-5 flex h-11 w-11 items-center justify-center rounded-full bg-primary-soft text-primary">
        <KeyRound className="h-5 w-5" aria-hidden />
      </div>
      <AuthHeading
        eyebrow={t('Password reset')}
        title={t('Choose a new password')}
        description={t('You’ll be signed out on every device, then you can sign in with the new password.')}
      />
      <form onSubmit={onSubmit} noValidate className="space-y-5">
        {serverError && <Alert tone="error">{serverError}</Alert>}
        <Field label={t('New password')} hint={t('At least 8 characters.')} error={errors.password}>
          {(p) => (
            <PasswordInput {...p} autoComplete="new-password" autoFocus value={password} onChange={(e) => setPassword(e.target.value)} />
          )}
        </Field>
        <Field label={t('Confirm password')} error={errors.confirm}>
          {(p) => <PasswordInput {...p} autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} />}
        </Field>
        <Button type="submit" size="lg" className="w-full" loading={busy}>
          {busy ? t('Saving…') : t('Change password')}
        </Button>
      </form>
      <p className="mt-8 border-t border-line pt-6 text-[13.5px] text-ink-3">
        <Link to="/sign-in" className="font-medium text-primary underline-offset-4 hover:underline">
          {t('Back to sign in')}
        </Link>
      </p>
    </AuthLayout>
  );
}
