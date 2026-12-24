import { t, tNodes } from '@/lib/i18n';
import { PhoneInput, phoneNumberError } from '@/components/ui/PhoneInput';
import { useState, type FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Check, Copy, MailCheck } from 'lucide-react';
import { peopleApi } from '@/lib/api/services';
import { qk, useDepartments, useHasFeature } from '@/lib/queries';
import { ApiError, errorMessage } from '@/lib/api/client';
import type { KnownRole } from '@/lib/api/types';
import { INVITABLE_ROLES, roleDescription, roleLabel } from '@/lib/roles';
import { emailError, hasErrors, type Errors } from '@/lib/validation';
import { Dialog } from '@/components/ui/Dialog';
import { Button } from '@/components/ui/Button';
import { Field, Input, Select } from '@/components/ui/Field';
import { Alert } from '@/components/ui/Feedback';
import { useToast } from '@/components/ui/Toast';
import { DepartmentPicker } from '@/components/departments/DepartmentPicker';

// The server's exact message (compared, never shown). i18n-ignore
const PENDING_INVITE = 'Email exists and invitation was not accepted'; // i18n-ignore

export function InviteDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  const [role, setRole] = useState<KnownRole>('employee');
  const [departmentIds, setDepartmentIds] = useState<string[]>([]);
  // Department documents (Max): the invited person joins these when they accept.
  const departmentsAllowed = useHasFeature('department_documents') === true;
  const departments = useDepartments(open && departmentsAllowed);
  const departmentList = departmentsAllowed ? (departments.data ?? []) : [];
  const [errors, setErrors] = useState<Errors<'email' | 'phone'>>({});
  const [serverError, setServerError] = useState<string | null>(null);
  const [pendingExists, setPendingExists] = useState(false);
  const [sent, setSent] = useState<{ email: string; url: string; emailed: boolean; reason: string | null } | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);

  function reset() {
    setEmail('');
    setPhone('');
    setRole('employee');
    setDepartmentIds([]);
    setErrors({});
    setServerError(null);
    setPendingExists(false);
    setSent(null);
    setCopied(false);
  }

  async function copyLink(url: string) {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      /* clipboard blocked; the link stays selectable */
    }
  }

  async function send(e?: FormEvent, resend = false) {
    e?.preventDefault();
    const next = { email: emailError(email), phone: phoneNumberError(phone) };
    setErrors(next);
    if (hasErrors(next)) return;
    setBusy(true);
    setServerError(null);
    try {
      // Only ids still in the list: a department deleted meanwhile is dropped rather than refused.
      const department_ids = departmentIds.filter((id) => departmentList.some((d) => d.department_id === id));
      const body = { email: email.trim(), phone: phone.trim(), role, ...(department_ids.length ? { department_ids } : {}) };
      const res = resend ? await peopleApi.reinvite(body) : await peopleApi.invite(body);
      setSent({ email: body.email, url: res.invite_url, emailed: res.email_sent, reason: res.email_error });
      setPendingExists(false);
      void qc.invalidateQueries({ queryKey: qk.invitations });
      if (res.email_sent) toast.success('Invitation sent', t('{email} will receive a link valid for 24 hours.', { email: body.email }));
      else toast.success('Invitation created', t('Copy the link and send it to them yourself.'));
    } catch (err) {
      if (!resend && err instanceof ApiError && err.message === PENDING_INVITE) {
        setPendingExists(true);
      } else if (err instanceof ApiError && /accepted/i.test(err.message)) {
        setServerError(t('This person has already joined your workspace.'));
      } else {
        setServerError(errorMessage(err));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o) reset();
        onOpenChange(o);
      }}
      busy={busy}
      title={sent ? (sent.emailed ? t('Invitation sent') : t('Invitation created')) : t('Invite a teammate')}
      description={sent ? undefined : t('They’ll get an email with a link to create their account. Links expire after 24 hours.')}
      footer={
        sent ? (
          <>
            <Button variant="secondary" onClick={reset}>
              {t('Invite another')}
            </Button>
            <Button onClick={() => onOpenChange(false)}>{t('Done')}</Button>
          </>
        ) : (
          <>
            <Button variant="secondary" onClick={() => onOpenChange(false)} disabled={busy}>
              {t('Cancel')}
            </Button>
            <Button type="submit" form="invite-form" loading={busy && !pendingExists}>
              {t('Send invitation')}
            </Button>
          </>
        )
      }
    >
      {sent ? (
        <div className="space-y-4 pb-4">
          {sent.emailed ? (
            <div className="flex items-start gap-3">
              <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-accent-soft text-accent">
                <MailCheck className="h-5 w-5" aria-hidden />
              </span>
              <p className="text-[14px] text-ink-2">
                {tNodes('We emailed an invitation to {email} to join as {role}. They’ll appear in your people list once they accept.', {
                  email: <strong className="font-medium text-ink">{sent.email}</strong>,
                  role: roleLabel(role),
                })}
              </p>
            </div>
          ) : (
            <Alert tone="warn" title={t('The invitation email couldn’t be sent')}>
              {sent.reason && <>{t(sent.reason)} </>}
              {tNodes('Copy the link below and send it to {email} yourself — by chat, text or your own email. It works the same way.', {
                email: <strong className="font-medium">{sent.email}</strong>,
              })}
            </Alert>
          )}
          <Field label={sent.emailed ? t('Or share the link directly') : t('Invitation link')} hint={t('Anyone with this link can join as this person until it’s used or expires in 24 hours.')}>
            {(p) => (
              <div className="flex gap-2">
                <Input {...p} readOnly value={sent.url} onFocus={(e) => e.currentTarget.select()} className="font-mono text-[12.5px]" />
                <Button
                  variant="secondary"
                  onClick={() => void copyLink(sent.url)}
                  icon={copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                >
                  {copied ? t('Copied') : t('Copy')}
                </Button>
              </div>
            )}
          </Field>
        </div>
      ) : (
        <form id="invite-form" onSubmit={(e) => void send(e)} noValidate className="space-y-4 pb-4">
          {serverError && <Alert tone="error">{serverError}</Alert>}
          {pendingExists && (
            <Alert
              tone="warn"
              title={t('An invitation is already waiting')}
              action={
                <Button size="sm" variant="secondary" loading={busy} onClick={() => void send(undefined, true)}>
                  {t('Send a new link')}
                </Button>
              }
            >
              {t('{email} was invited before but hasn’t joined. Send a fresh link if the old one expired.', { email })}
            </Alert>
          )}
          <Field label={t('Email address')} error={errors.email}>
            {(p) => (
              <Input
                {...p}
                type="email"
                autoFocus
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  setPendingExists(false);
                }}
                placeholder={t('colleague@company.com')}
              />
            )}
          </Field>
          <Field label={t('Phone')} error={errors.phone}>
            {(p) => <PhoneInput {...p} value={phone} onChange={setPhone} />}
          </Field>
          <Field label={t('Role')} hint={roleDescription(role)}>
            {(p) => (
              <Select {...p} value={role} onChange={(e) => setRole(e.target.value as KnownRole)}>
                {INVITABLE_ROLES.map((r) => (
                  <option key={r} value={r}>
                    {roleLabel(r)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          {departmentList.length > 0 && (
            <DepartmentPicker
              label={t('Departments')}
              departments={departmentList}
              value={departmentIds}
              onChange={setDepartmentIds}
              hint={t('They join these when they accept, and get answers from documents restricted to them.')}
            />
          )}
        </form>
      )}
    </Dialog>
  );
}
