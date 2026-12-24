import { t } from '@/lib/i18n';
import { PhoneInput, phoneNumberError } from '@/components/ui/PhoneInput';
import { useEffect, useState, type FormEvent } from 'react';
import { useLocation } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { LogOut } from 'lucide-react';
import { useAuth, useCurrentUser, ME_KEY } from '@/lib/auth/AuthProvider';
import { peopleApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import { roleDescription, roleLabel } from '@/lib/roles';
import { companyName } from '@/lib/storage';
import { hasErrors, required, type Errors } from '@/lib/validation';
import { PageHeader } from '@/components/layout/PageHeader';
import { Card, CardHeader } from '@/components/ui/Card';
import { Avatar } from '@/components/ui/Avatar';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Field, Input } from '@/components/ui/Field';
import { useToast } from '@/components/ui/Toast';
import { EmailNotificationsCard } from '@/components/EmailNotificationsCard';

export default function Profile() {
  const { user, role } = useCurrentUser();
  const { signOut } = useAuth();
  const qc = useQueryClient();
  const toast = useToast();
  const [name, setName] = useState(user.full_name);
  const [phone, setPhone] = useState(user.phone ?? '');
  const [errors, setErrors] = useState<Errors<'name' | 'phone'>>({});
  const [busy, setBusy] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const workspace = companyName.get(user.company_id);
  const { hash } = useLocation();

  // Emails link to /profile#notifications; the router doesn't scroll to anchors on its own.
  useEffect(() => {
    if (hash !== '#notifications') return;
    const id = window.setTimeout(() => document.getElementById('notifications')?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 150);
    return () => window.clearTimeout(id);
  }, [hash]);

  const dirty = name.trim() !== user.full_name || phone.trim() !== (user.phone ?? '');

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const next = { name: required(name, /* i18n */ 'your name'), phone: phone.trim() ? phoneNumberError(phone) : undefined };
    setErrors(next);
    if (hasErrors(next) || !dirty) return;
    const body: { full_name?: string; phone?: string } = {};
    if (name.trim() !== user.full_name) body.full_name = name.trim();
    if (phone.trim() !== (user.phone ?? '')) body.phone = phone.trim();
    setBusy(true);
    try {
      await peopleApi.updateOwnProfile(user.user_id, body);
      await qc.invalidateQueries({ queryKey: ME_KEY });
      toast.success('Profile updated');
    } catch (err) {
      toast.error('Couldn’t update your profile', errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader eyebrow={t('Account')} title={t('Profile')} description={t('Your personal details in this workspace.')} />

      <Card>
        <div className="flex flex-col gap-4 p-5 sm:flex-row sm:items-center">
          <Avatar name={user.full_name} seed={user.user_id} size="lg" />
          <div className="min-w-0 flex-1">
            <p className="truncate font-serif text-[22px] text-ink">{user.full_name}</p>
            <p className="truncate text-[14px] text-ink-3">{user.email}</p>
          </div>
          <Badge tone={role === 'admin' ? 'primary' : role === 'hr' ? 'violet' : 'accent'} dot>
            {roleLabel(role)}
          </Badge>
        </div>
        <dl className="grid gap-4 border-t border-line px-5 py-4 text-[13.5px] sm:grid-cols-2">
          <div>
            <dt className="text-ink-3">{t('Workspace')}</dt>
            <dd className="mt-0.5 text-ink">{workspace ?? 'Your company workspace'}</dd>
          </div>
          <div>
            <dt className="text-ink-3">{t('What you can do')}</dt>
            <dd className="mt-0.5 text-ink">{roleDescription(role)}</dd>
          </div>
        </dl>
      </Card>

      <Card className="mt-6">
        <CardHeader title={t('Personal details')} description={t('Your email and role are managed by your workspace administrator.')} />
        <form onSubmit={onSubmit} noValidate className="space-y-4 px-5 pb-5 pt-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={t('Full name')} error={errors.name}>
              {(p) => <Input {...p} value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />}
            </Field>
            <Field label={t('Phone')} error={errors.phone} optional>
              {(p) => <PhoneInput {...p} value={phone} onChange={setPhone} />}
            </Field>
          </div>
          <Field label={t('Email')}>
            {(p) => <Input {...p} value={user.email} disabled readOnly />}
          </Field>
          <div className="flex justify-end gap-2 pt-1">
            {dirty && (
              <Button
                variant="ghost"
                onClick={() => {
                  setName(user.full_name);
                  setPhone(user.phone ?? '');
                  setErrors({});
                }}
                disabled={busy}
              >
                {t('Discard')}
              </Button>
            )}
            <Button type="submit" loading={busy} disabled={!dirty}>
              {t('Save changes')}
            </Button>
          </div>
        </form>
      </Card>

      {(role === 'admin' || role === 'hr') && <EmailNotificationsCard className="mt-6 scroll-mt-6" />}

      <Card className="mt-6">
        <div className="flex flex-col gap-3 p-5 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <p className="text-[15px] font-semibold text-ink">{t('Sign out')}</p>
            <p className="text-[13px] text-ink-3">{t('End your session on this device.')}</p>
          </div>
          <Button
            variant="secondary"
            loading={signingOut}
            icon={<LogOut className="h-4 w-4" />}
            onClick={async () => {
              setSigningOut(true);
              await signOut();
            }}
          >
            {t('Sign out')}
          </Button>
        </div>
      </Card>
    </div>
  );
}
