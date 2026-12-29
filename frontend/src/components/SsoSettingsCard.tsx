import { t } from '@/lib/i18n';
import { useEffect, useState, type FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Info } from 'lucide-react';
import { ssoApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import type { SsoSettings } from '@/lib/api/types';
import { qk, useSsoSettings } from '@/lib/queries';
import { PROVIDER_MARKS } from '@/components/auth/SsoButtons';
import { UpgradeNotice } from '@/components/UpgradeNotice';
import { Card, CardHeader } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Field, Input } from '@/components/ui/Field';
import { ErrorState, Skeleton } from '@/components/ui/Feedback';
import { Switch } from '@/components/ui/Switch';
import { useToast } from '@/components/ui/Toast';

const cleanDomain = (value: string) => value.trim().toLowerCase().replace(/^@/, '');

/** Company settings: Google and Microsoft sign-in (admins, Max plan, app/auth/sso.py). */
export function SsoSettingsCard({ className }: { className?: string }) {
  const qc = useQueryClient();
  const toast = useToast();
  const settings = useSsoSettings();
  const [domain, setDomain] = useState('');
  const [busy, setBusy] = useState<'required' | 'domain' | null>(null);
  const [domainError, setDomainError] = useState<string | null>(null);

  useEffect(() => {
    if (settings.data) setDomain(settings.data.sso_domain ?? '');
  }, [settings.data]);

  const header = (
    <CardHeader
      title={t('Google and Microsoft sign-in')}
      description={t('Let your team sign in with their work Google or Microsoft account.')}
    />
  );

  if (settings.isPending) {
    return (
      <Card className={className}>
        {header}
        <div className="space-y-4 p-5">
          <Skeleton className="h-10" />
          <Skeleton className="h-10" />
        </div>
      </Card>
    );
  }

  if (settings.isError) {
    return (
      <Card className={className}>
        {header}
        <ErrorState message={errorMessage(settings.error)} onRetry={() => settings.refetch()} />
      </Card>
    );
  }

  const saved = settings.data;
  const anythingOn = saved.sso_required || !!saved.sso_domain;

  // Nothing to turn off, and nothing the plan lets them turn on.
  if (!saved.plan_allows && !anythingOn) {
    return (
      <UpgradeNotice
        compact
        className={className}
        title={t('Google and Microsoft sign-in is part of the Max plan')}
        description={t('Let your team sign in with their work accounts, require it for everyone but admins, and let colleagues join from your email domain.')}
      />
    );
  }

  async function save(body: { sso_required: boolean; sso_domain: string | null }, what: 'required' | 'domain') {
    setBusy(what);
    if (what === 'domain') setDomainError(null);
    try {
      const updated = await ssoApi.save(body);
      qc.setQueryData<SsoSettings>(qk.ssoSettings, updated);
      toast.success('Sign-in settings saved');
    } catch (err) {
      if (what === 'domain') setDomainError(errorMessage(err));
      else toast.error('Couldn’t save the sign-in settings', errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  function saveDomain(e: FormEvent) {
    e.preventDefault();
    const next = cleanDomain(domain);
    if (!next) return setDomainError(t('Enter a domain, like {example}.', { example: 'example.com' }));
    void save({ sso_required: saved.sso_required, sso_domain: next }, 'domain');
  }

  const noProviders = saved.providers.length === 0;
  const locked = !saved.plan_allows || noProviders;
  const typed = cleanDomain(domain);
  const suggestions = saved.verified_domains.filter((d) => d !== saved.sso_domain);

  return (
    <Card className={className}>
      {header}
      <div className="space-y-5 px-5 pb-5 pt-4">
        {saved.providers.length > 0 && (
          <div className="flex flex-wrap gap-2">
            {saved.providers.map((p) => {
              const Mark = PROVIDER_MARKS[p.id];
              return (
                <span key={p.id} className="inline-flex items-center gap-2 rounded-md border border-line px-2.5 py-1 text-[13px] text-ink-2">
                  {Mark && <Mark />}
                  {p.name}
                </span>
              );
            })}
          </div>
        )}

        {(noProviders || !saved.plan_allows) && (
          <p className="flex items-start gap-2 rounded-lg bg-sunken px-3 py-2.5 text-[13px] text-ink-2">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-ink-3" aria-hidden />
            {!saved.plan_allows
              ? t('Your plan no longer includes this, so these settings aren’t applied. You can still turn them off.')
              : t('Google and Microsoft sign-in isn’t set up on this Leadger server yet. Ask whoever runs it to turn it on.')}
          </p>
        )}

        <Switch
          checked={saved.sso_required}
          busy={busy === 'required'}
          disabled={locked && !saved.sso_required}
          onChange={(next) => void save({ sso_required: next, sso_domain: saved.sso_domain }, 'required')}
          label={t('Require Google or Microsoft sign-in')}
          description={t('Everyone except admins must sign in with their work account; passwords stop working for them. Admins keep their password so nobody gets locked out.')}
        />

        <form onSubmit={saveDomain} noValidate className="border-t border-line pt-5">
          <Field
            label={t('Join from your email domain')}
            error={domainError}
            hint={
              saved.sso_domain
                ? t('Anyone with a verified {domain} Google or Microsoft account can join as an employee.', { domain: saved.sso_domain })
                : saved.verified_domains.length
                  ? t('Colleagues who sign in with a verified account at this domain join as employees, without an invitation.')
                  : t('Sign in once with your own work Google or Microsoft account to prove the domain is yours.')
            }
          >
            {(p) => (
              <Input
                {...p}
                value={domain}
                onChange={(e) => setDomain(e.target.value)}
                placeholder="example.com"
                dir="ltr"
                autoComplete="off"
                spellCheck={false}
                disabled={locked && !saved.sso_domain}
              />
            )}
          </Field>
          {suggestions.length > 0 && !locked && (
            <div className="mt-2 flex flex-wrap items-center gap-2 text-[12.5px] text-ink-3">
              <span>{t('Your verified domains:')}</span>
              {suggestions.map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setDomain(d)}
                  className="rounded-md border border-line px-2 py-0.5 font-mono text-ink-2 hover:border-ink-3 hover:text-ink"
                  dir="ltr"
                >
                  {d}
                </button>
              ))}
            </div>
          )}
          <div className="mt-4 flex flex-wrap justify-end gap-2">
            {saved.sso_domain && (
              <Button
                variant="ghost"
                loading={busy === 'domain' && !typed}
                disabled={busy !== null}
                onClick={() => {
                  setDomain('');
                  void save({ sso_required: saved.sso_required, sso_domain: null }, 'domain');
                }}
              >
                {t('Stop domain joining')}
              </Button>
            )}
            {!locked && (
              <Button type="submit" loading={busy === 'domain' && !!typed} disabled={busy !== null || !typed || typed === saved.sso_domain}>
                {t('Save domain')}
              </Button>
            )}
          </div>
        </form>
      </div>
    </Card>
  );
}
