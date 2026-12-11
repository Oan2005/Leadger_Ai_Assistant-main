import { t } from '@/lib/i18n';
import { useId, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, CircleHelp, Clock3, FileUp, Flag, Gauge, MessagesSquare, UserPlus, Users } from 'lucide-react';
import { useCurrentUser } from '@/lib/auth/AuthProvider';
import { useDashboard, usePeople } from '@/lib/queries';
import { firstName, formatDate, formatDuration, formatNumber, formatPercent, formatRelative, greeting, humanize } from '@/lib/format';
import { normalizeRole, roleLabel } from '@/lib/roles';
import { PageHeader } from '@/components/layout/PageHeader';
import { StatTile } from '@/components/charts/StatTile';
import { VolumeChart, fillDays } from '@/components/charts/VolumeChart';
import { analyticsErrorMessage } from '@/components/charts/analyticsError';
import { StorageCard } from '@/components/StorageCard';
import { Card, CardHeader } from '@/components/ui/Card';
import { Avatar } from '@/components/ui/Avatar';
import { Badge } from '@/components/ui/Badge';
import { ButtonLink } from '@/components/ui/Button';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { confidenceLevel } from '@/components/assistant/Confidence';
import { RichText } from '@/components/assistant/RichText';
import { cn } from '@/lib/cn';
import type { RecentActivity } from '@/lib/api/types';

/** One recent question: who asked, when, the topic, the question and the assistant's answer (expandable). */
function RecentQuestion({ item }: { item: RecentActivity }) {
  const [open, setOpen] = useState(false);
  const answerId = useId();
  const level = item.confidence != null ? confidenceLevel(item.confidence) : null;
  return (
    <li className="px-5 py-4">
      <div className="flex items-center gap-3">
        <Avatar name={item.employee} size="sm" />
        <p className="min-w-0 flex-1 truncate text-[13.5px] text-ink-2">
          <span className="font-medium text-ink">{item.employee}</span>
          {item.role && <span className="text-ink-3"> · {roleLabel(normalizeRole(item.role))}</span>}
        </p>
        {item.topic && <Badge tone="violet">{humanize(item.topic)}</Badge>}
        <time
          dateTime={item.created_at}
          className="hidden shrink-0 text-end font-mono text-2xs text-ink-3 sm:block"
          title={formatDate(item.created_at, { dateStyle: 'medium', timeStyle: 'short' })}
        >
          {formatRelative(item.created_at)}
        </time>
      </div>
      {item.question && (
        <p dir="auto" className="mt-2.5 ps-11 text-[14px] font-medium leading-snug text-ink">
          {item.question}
        </p>
      )}
      {item.answer && (
        <div className="mt-2 ps-11">
          <div
            id={answerId}
            dir="auto"
            className={cn(
              'rounded-lg border-s-2 border-line-strong bg-sunken px-3 py-2 text-[13.5px] leading-relaxed text-ink-2',
              !open && 'line-clamp-2',
            )}
          >
            {open ? <RichText text={item.answer} /> : item.answer}
          </div>
          <div className="mt-1.5 flex items-center gap-3">
            <button
              type="button"
              onClick={() => setOpen((o) => !o)}
              aria-expanded={open}
              aria-controls={answerId}
              className="text-[12.5px] font-medium text-primary underline-offset-4 hover:underline"
            >
              {open ? t('Hide answer') : t('Show full answer')}
            </button>
            {level && (
              <span className="text-[12px] text-ink-3" title={level.hint}>
                {level.label}
              </span>
            )}
          </div>
        </div>
      )}
    </li>
  );
}

function TeamCard() {
  const people = usePeople();
  const counts = useMemo(() => {
    const c = { admin: 0, hr: 0, employee: 0 };
    (people.data ?? []).forEach((m) => c[normalizeRole(m.role)]++);
    return c;
  }, [people.data]);

  return (
    <Card>
      <CardHeader eyebrow={t('Team')} title={t('People')} actions={<Link to="/people" className="text-[13px] text-primary hover:underline">{t('Manage')}</Link>} />
      <div className="px-5 pb-5 pt-4">
        {people.isPending ? (
          <Skeleton className="h-16 w-full" />
        ) : people.isError ? (
          <p className="text-[13px] text-ink-3">{t('Team details are unavailable right now.')}</p>
        ) : (
          <>
            <p className="text-[28px] font-semibold leading-none text-ink">{formatNumber(people.data.length)}</p>
            <p className="mt-1 text-[12.5px] text-ink-3">{t('members with access')}</p>
            <dl className="mt-4 grid grid-cols-3 gap-2 border-t border-line pt-4 text-center">
              {(['admin', 'hr', 'employee'] as const).map((r) => (
                <div key={r}>
                  <dd className="font-semibold text-ink tabular">{counts[r]}</dd>
                  <dt className="text-2xs text-ink-3">{roleLabel(r)}</dt>
                </div>
              ))}
            </dl>
          </>
        )}
      </div>
    </Card>
  );
}

export default function Overview() {
  const { user, role } = useCurrentUser();
  const dash = useDashboard();
  const o = dash.data?.overview;
  const volume = useMemo(() => fillDays(dash.data?.questionsOverTime ?? [], 30), [dash.data]);
  const loading = dash.isPending;

  const conf = o?.avg_confidence != null ? confidenceLevel(o.avg_confidence) : null;
  const share = (n: number) => (o && o.total_questions ? formatPercent(n / o.total_questions) : '—');

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        eyebrow={formatDate(new Date().toISOString(), { weekday: 'long', month: 'long', day: 'numeric' })}
        title={`${greeting()}, ${firstName(user.full_name)}`}
        description={t('Here’s how your team is using the HR assistant.')}
        actions={
          role === 'admin' && (
            <>
              <ButtonLink to="/people" variant="secondary" icon={<UserPlus className="h-4 w-4" />}>
                {t('Invite people')}
              </ButtonLink>
              <ButtonLink to="/documents" icon={<FileUp className="h-4 w-4" />}>
                {t('Upload documents')}
              </ButtonLink>
            </>
          )
        }
      />

      {dash.isError ? (
        <Card>
          <ErrorState message={analyticsErrorMessage(dash.error)} onRetry={() => void dash.refetch()} />
        </Card>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <StatTile label={t('Questions asked')} icon={MessagesSquare} loading={loading} value={formatNumber(o?.total_questions)} hint={t('All time')} />
            <StatTile label={t('Employees asking')} icon={Users} loading={loading} value={formatNumber(o?.active_users)} hint={t('Asked at least one question')} />
            <StatTile
              label={t('Average confidence')}
              icon={Gauge}
              loading={loading}
              value={formatPercent(o?.avg_confidence)}
              hint={conf ? `${conf.label} on average` : t('No answers yet')}
            />
            <StatTile label={t('Average response time')} icon={Clock3} loading={loading} value={formatDuration(o?.avg_response_time_ms)} hint={t('From question to complete answer')} />
          </div>

          <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
            <Card>
              <CardHeader
                eyebrow={t('Last 30 days')}
                title={t('Questions per day')}
                actions={<Link to="/analytics" className="inline-flex items-center gap-1 text-[13px] text-primary hover:underline">{t('Analytics')} <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" /></Link>}
              />
              <div className="mt-4">{loading ? <Skeleton className="mx-5 mb-5 h-60" /> : <VolumeChart data={volume} />}</div>
            </Card>

            <Card>
              <CardHeader eyebrow={t('Needs attention')} title={t('Answer quality')} description={t('Classified automatically after each conversation.')} />
              <div className="space-y-3 px-5 pb-5 pt-4">
                {[
                  { icon: CircleHelp, label: t('Unresolved questions'), value: o?.unresolved_questions, hint: t('The answer didn’t fully address the question'), tone: 'warn' as const },
                  { icon: Flag, label: t('Flagged for HR review'), value: o?.hr_reviews, hint: t('May need a person to follow up'), tone: 'danger' as const },
                ].map((row) => (
                  <div key={row.label} className="flex items-start gap-3 rounded-lg border border-line bg-sunken/60 p-3.5">
                    <span className={row.tone === 'warn' ? 'mt-0.5 text-warn' : 'mt-0.5 text-danger'}>
                      <row.icon className="h-4 w-4" aria-hidden />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-baseline justify-between gap-2">
                        <p className="text-[13.5px] font-medium text-ink">{row.label}</p>
                        {loading ? <Skeleton className="h-5 w-8" /> : <p className="text-[18px] font-semibold text-ink">{formatNumber(row.value)}</p>}
                      </div>
                      <p className="mt-0.5 text-[12.5px] text-ink-3">
                        {row.hint}
                        {!loading && row.value != null && ` · ${share(row.value)} of questions`}
                      </p>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          </div>
        </>
      )}

      <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
        <Card>
          <CardHeader
            eyebrow={t('Recent activity')}
            title={t('Latest questions')}
            description={t('The ten most recent questions to the assistant, who asked them and what it answered.')}
          />
          <div className="mt-3">
            {loading ? (
              <div className="space-y-3 px-5 pb-5">
                {Array.from({ length: 4 }).map((_, i) => (
                  <Skeleton key={i} className="h-10 w-full" />
                ))}
              </div>
            ) : dash.isError ? (
              <p className="px-5 pb-5 text-[13px] text-ink-3">{t('Activity is unavailable right now.')}</p>
            ) : !dash.data.recentActivity.length ? (
              <EmptyState icon={MessagesSquare} title={t('No conversations yet')} description={t('When employees ask the assistant a question, it shows up here.')} />
            ) : (
              <ul className="divide-y divide-line border-t border-line">
                {dash.data.recentActivity.map((a) => (
                  <RecentQuestion key={a.conversation_id} item={a} />
                ))}
              </ul>
            )}
          </div>
        </Card>

        <div className="space-y-6">
          <StorageCard />
          {role === 'admin' && <TeamCard />}
        </div>
      </div>
    </div>
  );
}
