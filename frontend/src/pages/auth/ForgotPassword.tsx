import { useState, type FormEvent } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { ArrowLeft, MailCheck } from 'lucide-react';
import { AuthHeading, AuthLayout } from '@/components/layout/AuthLayout';
import { Button } from '@/components/ui/Button';
import { Field, Input } from '@/components/ui/Field';
import { Alert } from '@/components/ui/Feedback';
import { authApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import { t } from '@/lib/i18n';
import { emailError } from '@/lib/validation';

export default function ForgotPassword() {
  const location = useLocation();
  const [email, setEmail] = useState((location.state as { email?: string } | null)?.email ?? '');
  const [error, setError] = useState<string | undefined>();
  const [serverError, setServerError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sentTo, setSentTo] = useState<string | null>(null);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const problem = emailError(email);
    setError(problem);
    if (problem) return;
    setBusy(true);
    setServerError(null);
    try {
      await authApi.forgotPassword(email.trim());
      setSentTo(email.trim());
    } catch (err) {
      setServerError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const back = (
    <Link to="/sign-in" className="inline-flex items-center gap-1.5 text-[13.5px] font-medium text-primary underline-offset-4 hover:underline">
      <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden />
      {t('Back to sign in')}
    </Link>
  );

  if (sentTo) {
    return (
      <AuthLayout>
        <div className="mb-5 flex h-11 w-11 items-center justify-center rounded-full bg-accent-soft text-accent">
          <MailCheck className="h-5 w-5" aria-hidden />
        </div>
        <AuthHeading
          title={t('Check your email')}
          description={t('If {email} has a Leadger account, we sent it a link to choose a new password. The link expires in 1 hour.', { email: sentTo })}
        />
        <p className="text-[13.5px] text-ink-3">{t('No email after a few minutes? Check your spam folder, or try again.')}</p>
        <div className="mt-8 flex flex-wrap items-center gap-4">
          {back}
          <Button variant="ghost" onClick={() => setSentTo(null)}>
            {t('Try again')}
          </Button>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout>
      <AuthHeading
        eyebrow={t('Password reset')}
        title={t('Forgot your password?')}
        description={t('Enter the email you sign in with, and we’ll send you a link to choose a new password.')}
      />
      <form onSubmit={onSubmit} noValidate className="space-y-5">
        {serverError && <Alert tone="error">{serverError}</Alert>}
        <Field label={t('Work email')} error={error}>
          {(p) => (
            <Input
              {...p}
              type="email"
              autoComplete="email"
              autoFocus
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="name@company.com"
            />
          )}
        </Field>
        <Button type="submit" size="lg" className="w-full" loading={busy}>
          {busy ? t('Sending…') : t('Send reset link')}
        </Button>
      </form>
      <div className="mt-8 border-t border-line pt-6">{back}</div>
    </AuthLayout>
  );
}
