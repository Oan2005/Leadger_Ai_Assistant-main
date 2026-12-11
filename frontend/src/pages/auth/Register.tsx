import { t, tNodes } from '@/lib/i18n';
import { PhoneInput, phoneNumberError } from '@/components/ui/PhoneInput';
import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { MailCheck } from 'lucide-react';
import { AuthHeading, AuthLayout } from '@/components/layout/AuthLayout';
import { Button, ButtonLink } from '@/components/ui/Button';
import { Field, Input, PasswordInput } from '@/components/ui/Field';
import { Alert } from '@/components/ui/Feedback';
import { authApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import { useAuth } from '@/lib/auth/AuthProvider';
import { companyName } from '@/lib/storage';
import { slugify } from '@/lib/format';
import { emailError, hasErrors, namespaceError, passwordError, required, type Errors } from '@/lib/validation';

type K = 'company' | 'namespace' | 'name' | 'email' | 'phone' | 'password' | 'confirm';

export default function Register() {
  const { signIn } = useAuth();
  const navigate = useNavigate();
  const [form, setForm] = useState({ company: '', namespace: '', name: '', email: '', phone: '', password: '', confirm: '' });
  const [nsTouched, setNsTouched] = useState(false);
  const [errors, setErrors] = useState<Errors<K>>({});
  const [serverError, setServerError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [needsConfirmation, setNeedsConfirmation] = useState<string | null>(null);

  const set = (k: K, v: string) =>
    setForm((f) => {
      const next = { ...f, [k]: v };
      if (k === 'company' && !nsTouched) next.namespace = slugify(v);
      return next;
    });

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const next: Errors<K> = {
      company: required(form.company, /* i18n */ 'your company name'),
      namespace: namespaceError(form.namespace),
      name: required(form.name, /* i18n */ 'your full name'),
      email: emailError(form.email),
      phone: phoneNumberError(form.phone),
      password: passwordError(form.password),
      confirm: form.confirm !== form.password ? t('Passwords don’t match.') : undefined,
    };
    setErrors(next);
    if (hasErrors(next)) return;

    setBusy(true);
    setServerError(null);
    let created = false;
    try {
      const res = await authApi.registerCompany({
        company_name: form.company.trim(),
        namespace: form.namespace,
        full_name: form.name.trim(),
        email: form.email.trim(),
        phone: form.phone.trim(),
        password: form.password,
      });
      created = true;
      companyName.set(res.data.company_id, form.company.trim());
      await signIn(form.email.trim(), form.password);
      navigate('/overview', { replace: true });
    } catch (err) {
      if (created) {
        // Account exists but sign-in failed — typically because Supabase requires email confirmation first.
        setNeedsConfirmation(form.email.trim());
      } else {
        setServerError(errorMessage(err));
      }
      setBusy(false);
    }
  }

  if (needsConfirmation) {
    return (
      <AuthLayout>
        <div className="text-center">
          <div className="mx-auto mb-5 flex h-12 w-12 items-center justify-center rounded-full bg-accent-soft text-accent">
            <MailCheck className="h-6 w-6" aria-hidden />
          </div>
          <h1 className="text-[28px] text-ink">{t('Your workspace is ready')}</h1>
          <p className="mt-3 text-[14.5px] text-ink-2">
            {tNodes('We created {company}. If your sign-in provider asks for email confirmation, check {email} first, then sign in.', {
              company: <strong className="font-medium text-ink">{form.company}</strong>,
              email: <strong className="font-medium text-ink">{needsConfirmation}</strong>,
            })}
          </p>
          <ButtonLink to="/sign-in" state={{ email: needsConfirmation }} size="lg" className="mt-8 w-full">
            {t('Continue to sign in')}
          </ButtonLink>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout>
      <AuthHeading
        eyebrow={t('Create a workspace')}
        title={t('Register your company')}
        description={t('You’ll become the workspace administrator and can invite your team afterwards.')}
      />

      <form onSubmit={onSubmit} noValidate className="space-y-8">
        {serverError && <Alert tone="error">{serverError}</Alert>}

        <fieldset className="space-y-4">
          <legend className="eyebrow mb-3">{t('01 — Company')}</legend>
          <Field label={t('Company name')} error={errors.company}>
            {(p) => <Input {...p} autoComplete="organization" value={form.company} onChange={(e) => set('company', e.target.value)} placeholder={t('SkyJet Logistics')} />}
          </Field>
          <Field
            label={t('Workspace ID')}
            error={errors.namespace}
            hint={t('A permanent, unique identifier for your company’s knowledge base. Lowercase letters, numbers and hyphens.')}
          >
            {(p) => (
              <Input
                {...p}
                value={form.namespace}
                onChange={(e) => {
                  setNsTouched(true);
                  set('namespace', e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ''));
                }}
                className="font-mono text-[13.5px]"
                spellCheck={false}
                placeholder={t('skyjet-logistics')}
              />
            )}
          </Field>
        </fieldset>

        <fieldset className="space-y-4">
          <legend className="eyebrow mb-3">{t('02 — Administrator account')}</legend>
          <Field label={t('Full name')} error={errors.name}>
            {(p) => <Input {...p} autoComplete="name" value={form.name} onChange={(e) => set('name', e.target.value)} />}
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={t('Work email')} error={errors.email}>
              {(p) => <Input {...p} type="email" autoComplete="email" value={form.email} onChange={(e) => set('email', e.target.value)} />}
            </Field>
            <Field label={t('Phone')} error={errors.phone}>
              {(p) => <PhoneInput {...p} value={form.phone} onChange={(v) => set('phone', v)} />}
            </Field>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={t('Password')} error={errors.password} hint={!errors.password ? t('At least 8 characters.') : undefined}>
              {(p) => <PasswordInput {...p} autoComplete="new-password" value={form.password} onChange={(e) => set('password', e.target.value)} />}
            </Field>
            <Field label={t('Confirm password')} error={errors.confirm}>
              {(p) => <PasswordInput {...p} autoComplete="new-password" value={form.confirm} onChange={(e) => set('confirm', e.target.value)} />}
            </Field>
          </div>
        </fieldset>

        <Button type="submit" size="lg" className="w-full" loading={busy}>
          {busy ? t('Creating your workspace…') : t('Create workspace')}
        </Button>
      </form>

      <p className="mt-8 border-t border-line pt-6 text-[13.5px] text-ink-3">
        {t('Already have an account?')}{' '}
        <Link to="/sign-in" className="font-medium text-primary underline-offset-4 hover:underline">
          {t('Sign in')}
        </Link>
      </p>
    </AuthLayout>
  );
}
