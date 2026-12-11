import { useState, type FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Check, Copy, MailCheck } from 'lucide-react';
import { peopleApi } from '@/lib/api/services';
import { qk } from '@/lib/queries';
import { ApiError, errorMessage } from '@/lib/api/client';
import type { KnownRole } from '@/lib/api/types';
import { INVITABLE_ROLES, ROLE_DESCRIPTION, ROLE_LABEL } from '@/lib/roles';
import { emailError, hasErrors, phoneError, type Errors } from '@/lib/validation';
import { Dialog } from '@/components/ui/Dialog';
import { Button } from '@/components/ui/Button';
import { Field, Input, Select } from '@/components/ui/Field';
import { Alert } from '@/components/ui/Feedback';
import { useToast } from '@/components/ui/Toast';

const PENDING_INVITE = 'Email exists and invitation was not accepted';

export function InviteDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  const [role, setRole] = useState<KnownRole>('employee');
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
    const next = { email: emailError(email), phone: phoneError(phone) };
    setErrors(next);
    if (hasErrors(next)) return;
    setBusy(true);
    setServerError(null);
    try {
      const body = { email: email.trim(), phone: phone.trim(), role };
      const res = resend ? await peopleApi.reinvite(body) : await peopleApi.invite(body);
      setSent({ email: body.email, url: res.invite_url, emailed: res.email_sent, reason: res.email_error });
      setPendingExists(false);
      void qc.invalidateQueries({ queryKey: qk.invitations });
      if (res.email_sent) toast.success('Invitation sent', `${body.email} will receive a link valid for 24 hours.`);
      else toast.success('Invitation created', 'Copy the link and send it to them yourself.');
    } catch (err) {
      if (!resend && err instanceof ApiError && err.message === PENDING_INVITE) {
        setPendingExists(true);
      } else if (err instanceof ApiError && /accepted/i.test(err.message)) {
        setServerError('This person has already joined your workspace.');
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
      title={sent ? (sent.emailed ? 'Invitation sent' : 'Invitation created') : 'Invite a teammate'}
      description={sent ? undefined : 'They’ll get an email with a link to create their account. Links expire after 24 hours.'}
      footer={
        sent ? (
          <>
            <Button variant="secondary" onClick={reset}>
              Invite another
            </Button>
            <Button onClick={() => onOpenChange(false)}>Done</Button>
          </>
        ) : (
          <>
            <Button variant="secondary" onClick={() => onOpenChange(false)} disabled={busy}>
              Cancel
            </Button>
            <Button type="submit" form="invite-form" loading={busy && !pendingExists}>
              Send invitation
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
                We emailed an invitation to <strong className="font-medium text-ink">{sent.email}</strong> to join as {ROLE_LABEL[role].toLowerCase() === 'hr' ? 'HR' : `an ${ROLE_LABEL[role].toLowerCase()}`}.
                They’ll appear in your people list once they accept.
              </p>
            </div>
          ) : (
            <Alert tone="warn" title="The invitation email couldn’t be sent">
              {sent.reason && <>{sent.reason} </>}
              Copy the link below and send it to <strong className="font-medium">{sent.email}</strong> yourself — by chat, text or your own email. It works the same way.
            </Alert>
          )}
          <Field label={sent.emailed ? 'Or share the link directly' : 'Invitation link'} hint="Anyone with this link can join as this person until it’s used or expires in 24 hours.">
            {(p) => (
              <div className="flex gap-2">
                <Input {...p} readOnly value={sent.url} onFocus={(e) => e.currentTarget.select()} className="font-mono text-[12.5px]" />
                <Button
                  variant="secondary"
                  onClick={() => void copyLink(sent.url)}
                  icon={copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                >
                  {copied ? 'Copied' : 'Copy'}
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
              title="An invitation is already waiting"
              action={
                <Button size="sm" variant="secondary" loading={busy} onClick={() => void send(undefined, true)}>
                  Send a new link
                </Button>
              }
            >
              {email} was invited before but hasn’t joined. Send a fresh link if the old one expired.
            </Alert>
          )}
          <Field label="Email address" error={errors.email}>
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
                placeholder="colleague@company.com"
              />
            )}
          </Field>
          <Field label="Phone" error={errors.phone}>
            {(p) => <Input {...p} type="tel" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+966 5x xxx xxxx" />}
          </Field>
          <Field label="Role" hint={ROLE_DESCRIPTION[role]}>
            {(p) => (
              <Select {...p} value={role} onChange={(e) => setRole(e.target.value as KnownRole)}>
                {INVITABLE_ROLES.map((r) => (
                  <option key={r} value={r}>
                    {ROLE_LABEL[r]}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </form>
      )}
    </Dialog>
  );
}
