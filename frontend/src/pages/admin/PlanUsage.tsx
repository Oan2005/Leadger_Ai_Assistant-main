import { t, tn } from '@/lib/i18n';
import type { ReactNode } from 'react';
import { Check, Database, Info, MessagesSquare, Minus, Users, type LucideIcon } from 'lucide-react';
import { cn } from '@/lib/cn';
import { errorMessage } from '@/lib/api/client';
import type { CompanyUsage, PlanFeature, PlanKey, PlanLimits } from '@/lib/api/types';
import { useUsage } from '@/lib/queries';
import { formatDate, formatNumber } from '@/lib/format';
import { PageHeader } from '@/components/layout/PageHeader';
import { Card, CardHeader } from '@/components/ui/Card';
import { Badge } from '@/components/ui/Badge';
import { Alert, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { Table, Td, Th, THead, Tr } from '@/components/ui/Table';

const WARN_AT = 0.8;

/** Plan names are product names; only "Free" is translated. */
const planName = (plan: { key: PlanKey; name: string }) => (plan.key === 'free' ? t('Free') : plan.name);

const fraction = (used: number | null, limit: number | null) => (used === null || !limit ? 0 : used / limit);

function Meter({
  icon: Icon,
  label,
  used,
  limit,
  unit,
  hint,
}: {
  icon: LucideIcon;
  label: string;
  used: number | null;
  limit: number | null;
  unit: string;
  hint: ReactNode;
}) {
  const share = fraction(used, limit);
  const percent = Math.min(100, Math.round(share * 100));
  return (
    <Card className="p-5">
      <div className="flex items-center gap-2 text-[13px] text-ink-3">
        <Icon className="h-4 w-4" aria-hidden />
        {label}
      </div>
      <p className="mt-3 flex items-baseline gap-1.5">
        <span className="font-serif text-[30px] leading-none text-ink tabular">{used === null ? '—' : formatNumber(used)}</span>
        <span className="text-[13px] text-ink-3">
          {limit === null ? t('of unlimited {unit}', { unit }) : t('of {limit} {unit}', { limit: formatNumber(limit), unit })}
        </span>
      </p>
      {limit !== null && (
        <div
          className="mt-4 h-2 overflow-hidden rounded-full bg-ink/[0.07]"
          role="meter"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={limit}
          aria-valuenow={used ?? 0}
        >
          <div
            className={cn('h-full rounded-full transition-[width] duration-500', share >= 1 ? 'bg-danger' : share >= WARN_AT ? 'bg-warn' : 'bg-accent')}
            style={{ width: `${Math.max(percent, used ? 1.5 : 0)}%` }}
          />
        </div>
      )}
      <p className="mt-3 text-[12.5px] text-ink-3">{hint}</p>
    </Card>
  );
}

/** The meters at or over the warning level, for the banner above them. */
function limitWarning(u: CompanyUsage): { tone: 'warn' | 'error'; text: string } | null {
  const full: string[] = [];
  const near: string[] = [];
  const check = (name: string, used: number | null, limit: number | null) => {
    const share = fraction(used, limit);
    if (share >= 1) full.push(name);
    else if (share >= WARN_AT) near.push(name);
  };
  check(t('questions today'), u.questions.used, u.questions.limit);
  check(t('storage'), u.storage.used, u.storage.limit);
  check(t('members'), u.members.used + u.members.pending_invitations, u.members.limit);
  if (full.length) return { tone: 'error', text: t('You’ve reached your plan’s limit for: {items}.', { items: full.join(t(', ')) }) };
  if (near.length) return { tone: 'warn', text: t('You’re close to your plan’s limit for: {items}.', { items: near.join(t(', ')) }) };
  return null;
}

function Included({ yes }: { yes: boolean }) {
  return yes ? (
    <Check className="ms-auto h-4 w-4 text-accent" aria-label={t('Included')} />
  ) : (
    <Minus className="ms-auto h-4 w-4 text-ink-3" aria-label={t('Not included')} />
  );
}

const feature = (label: string, key: PlanFeature) => ({ label, value: (p: PlanLimits) => <Included yes={p.features.includes(key)} /> });

function PlanTable({ plans, current }: { plans: PlanLimits[]; current: PlanKey }) {
  const rows: { label: string; value: (p: PlanLimits) => ReactNode }[] = [
    { label: t('Questions per day'), value: (p) => formatNumber(p.questions_per_day) },
    { label: t('Document storage (chunks)'), value: (p) => formatNumber(p.chunks) },
    { label: t('Members'), value: (p) => (p.members === null ? t('Unlimited') : formatNumber(p.members)) },
    feature(t('Missing-policy suggestions'), 'policy_gaps'),
    feature(t('CSV and PDF exports'), 'exports'),
    feature(t('Weekly HR report email'), 'weekly_report'),
    feature(t('Document review reminders'), 'review_reminders'),
    feature(t('Approved answers'), 'approved_answers'),
    feature(t('Department documents'), 'department_documents'),
    feature(t('Audit log'), 'audit_log'),
    feature(t('Google and Microsoft sign-in'), 'sso'),
    feature(t('Asking from Slack'), 'slack'),
  ];
  return (
    <Table>
      <THead>
        <tr>
          <Th>
            <span className="sr-only">{t('Limit')}</span>
          </Th>
          {plans.map((p) => (
            <Th key={p.key} className={cn('text-end', p.key === current && 'text-ink')}>
              <span className="inline-flex items-center gap-2">
                {planName(p)}
                {p.key === current && <Badge tone="primary">{t('Current')}</Badge>}
              </span>
            </Th>
          ))}
        </tr>
      </THead>
      <tbody>
        {rows.map((row) => (
          <Tr key={row.label}>
            <Td className="text-ink-2">{row.label}</Td>
            {plans.map((p) => (
              <Td key={p.key} className={cn('text-end tabular', p.key === current ? 'font-medium text-ink' : 'text-ink-2')}>
                {row.value(p)}
              </Td>
            ))}
          </Tr>
        ))}
      </tbody>
    </Table>
  );
}

export default function PlanUsage() {
  const { data, isPending, isError, error, refetch } = useUsage();

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        eyebrow={t('Manage')}
        title={t('Plan & usage')}
        description={t('Your company’s plan and how much of it you’ve used.')}
        actions={data && <Badge tone="primary">{t('{plan} plan', { plan: planName({ key: data.plan, name: data.plan_name }) })}</Badge>}
      />

      {isPending ? (
        <div className="grid gap-4 sm:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-40 w-full" />
          ))}
        </div>
      ) : isError ? (
        <Card>
          <ErrorState className="py-10" message={errorMessage(error)} onRetry={() => void refetch()} />
        </Card>
      ) : (
        <>
          {(() => {
            const warning = limitWarning(data);
            return warning && <Alert tone={warning.tone} className="mb-6" title={warning.text} />;
          })()}

          <div className="grid gap-4 sm:grid-cols-3">
            <Meter
              icon={MessagesSquare}
              label={t('Questions today')}
              used={data.questions.used}
              limit={data.questions.limit}
              unit={t('questions')}
              hint={t('Starts again at {time}. Greetings and questions with no matching documents don’t count.', {
                time: formatDate(data.questions.resets_at, { timeStyle: 'short' }),
              })}
            />
            <Meter
              icon={Database}
              label={t('Document storage')}
              used={data.storage.used}
              limit={data.storage.limit}
              unit={t('chunks')}
              hint={
                data.storage.used === null
                  ? t('Storage usage is unavailable right now. Try again in a moment.')
                  : t('Indexed passages from your documents, archived ones included.')
              }
            />
            <Meter
              icon={Users}
              label={t('Members')}
              used={data.members.used + data.members.pending_invitations}
              limit={data.members.limit}
              unit={t('seats')}
              hint={
                <>
                  {tn(data.members.used, '{n} person', '{n} people')}
                  {' · '}
                  {tn(data.members.pending_invitations, '{n} pending invitation', '{n} pending invitations')}
                </>
              }
            />
          </div>

          <Card className="mt-6">
            <CardHeader
              eyebrow={t('Plans')}
              title={t('Compare plans')}
              description={t('A smaller plan never deletes anything: only new questions, uploads and invitations over its limits are refused.')}
            />
            <div className="mt-4">
              <PlanTable plans={data.plans} current={data.plan} />
            </div>
            <p className="flex items-center gap-2 border-t border-line px-5 py-4 text-[13px] text-ink-3">
              <Info className="h-4 w-4 shrink-0 text-primary" aria-hidden />
              {t('Upgrades aren’t available in the app yet. Contact the Leadger team to change your plan.')}
            </p>
          </Card>
        </>
      )}
    </div>
  );
}
