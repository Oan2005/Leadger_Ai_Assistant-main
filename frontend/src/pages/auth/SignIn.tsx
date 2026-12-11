import { useState, type FormEvent } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import { AuthHeading, AuthLayout } from '@/components/layout/AuthLayout';
import { Button } from '@/components/ui/Button';
import { Field, Input, PasswordInput } from '@/components/ui/Field';
import { Alert } from '@/components/ui/Feedback';
import { useAuth } from '@/lib/auth/AuthProvider';
import { errorMessage } from '@/lib/api/client';
import { homePath, normalizeRole } from '@/lib/roles';
import { emailError, hasErrors, type Errors } from '@/lib/validation';

export default function SignIn() {
  const { signIn, sessionNotice } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string; email?: string; notice?: string } | null) ?? {};

  const [email, setEmail] = useState(from.email ?? '');
  const [password, setPassword] = useState('');
  const [errors, setErrors] = useState<Errors<'email' | 'password'>>({});
  const [serverError, setServerError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const next = { email: emailError(email), password: password ? undefined : 'Enter your password.' };
    setErrors(next);
    if (hasErrors(next)) return;

    setBusy(true);
    setServerError(null);
    try {
      const user = await signIn(email.trim(), password);
      const target = from.from && from.from !== '/' ? from.from : homePath(normalizeRole(user.role));
      navigate(target, { replace: true });
    } catch (err) {
      setServerError(errorMessage(err));
      setBusy(false);
    }
  }

  const notice = from.notice ?? sessionNotice;

  return (
    <AuthLayout>
      <AuthHeading eyebrow="Welcome back" title="Sign in to Leadger" description="Use the email and password for your company workspace." />

      <form onSubmit={onSubmit} noValidate className="space-y-5">
        {notice && !serverError && <Alert tone="info">{notice}</Alert>}
        {serverError && <Alert tone="error">{serverError}</Alert>}

        <Field label="Work email" error={errors.email}>
          {(p) => (
            <Input
              {...p}
              type="email"
              autoComplete="email"
              autoFocus={!email}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="name@company.com"
            />
          )}
        </Field>

        <Field label="Password" error={errors.password}>
          {(p) => (
            <PasswordInput
              {...p}
              autoComplete="current-password"
              autoFocus={!!email}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          )}
        </Field>

        <Button type="submit" size="lg" className="w-full" loading={busy} icon={!busy && <ArrowRight className="h-4 w-4 rtl:rotate-180" />}>
          {busy ? 'Signing in…' : 'Sign in'}
        </Button>
      </form>

      <div className="mt-8 space-y-2 border-t border-line pt-6 text-[13.5px] text-ink-3">
        <p>
          New to Leadger?{' '}
          <Link to="/register" className="font-medium text-primary underline-offset-4 hover:underline">
            Register your company
          </Link>
        </p>
        <p>Joining a team? Open the invitation link from your email to create your account.</p>
      </div>
    </AuthLayout>
  );
}
