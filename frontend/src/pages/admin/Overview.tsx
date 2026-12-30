import { t } from '@/lib/i18n';
import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, CircleHelp, Clock3, FileUp, Flag, Gauge, MessagesSquare, UserPlus, Users } from 'lucide-react';
import { useCurrentUser } from '@/lib/auth/AuthProvider';
import { cn } from '@/lib/cn';
import { useDashboard, usePeople, useRecentQuestions } from '@/lib/queries';
import { firstName, formatDate, formatDuration, formatNumber, formatPercent, greeting, humanize } from '@/lib/format';
import { normalizeRole, roleLabel } from '@/lib/roles';
import { PageHeader } from '@/components/layout/PageHeader';
import { StatTile } from '@/components/charts/StatTile';
import { VolumeChart, fillDays } from '@/components/charts/VolumeChart';
import { analyticsErrorMessage } from '@/components/charts/analyticsError';
import { StorageCard } from '@/components/StorageCard';
import { Card, CardHeader } from '@/components/ui/Card';
import { ButtonLink } from '@/components/ui/Button';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { confidenceLevel } from '@/components/assistant/Confidence';
import { QuestionItem } from '@/components/assistant/QuestionItem';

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

/** How many categories show before "More categories". */
const TOPICS_SHOWN = 6;

/** The newest questions, of all categories or one. Greetings and thanks are left out by the server. */
function LatestQuestions() {
  const dash = useDashboard();
  const [topic, setTopic] = useState<string | null>(null);
  const [allTopics, setAllTopics] = useState(false);
  const byTopic = useRecentQuestions(topic);

  const topics = dash.data?.topics ?? []; // most asked first
  const visible = allTopics ? topics : topics.filter((c, i) => i < TOPICS_SHOWN || c.label === topic);
  const list = topic === null ? dash : byTopic;
  const items = topic === null ? dash.data?.recentActivity : byTopic.data;
  const chip = (value: string | null, label: string, count: number) => (
    <button
      key={value ?? ''}
      type="button"
      aria-pressed={topic === value}
      onClick={() => setTopic(value)}
      className={cn(
        'inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-[13px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40',
        topic === value ? 'border-primary bg-primary text-primary-fg' : 'border-line-strong bg-surface text-ink-2 hover:bg-sunken hover:text-ink',
      )}
    >
      {label}
      <span className={cn('tabular text-[12px]', topic === value ? 'opacity-80' : 'text-ink-3')}>{formatNumber(count)}</span>
    </button>
  );

  return (
    <Card>
      <CardHeader
        eyebrow={t('Recent activity')}
        title={t('Latest questions')}
        description={t('The most recent questions to the assistant, up to ten per category. Greetings and thanks aren’t shown.')}
      />
      {dash.data && topics.length > 0 && (
        <div role="group" aria-label={t('Filter by category')} className="mt-3 flex flex-wrap gap-2 px-5">
          {chip(null, t('All'), dash.data.overview.total_questions)}
          {visible.map((c) => chip(c.label, humanize(c.label), c.count))}
          {topics.length > TOPICS_SHOWN && (
            <button
              type="button"
              aria-expanded={allTopics}
              onClick={() => setAllTopics((v) => !v)}
              className="h-8 rounded-full px-2 text-[13px] font-medium text-primary underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
            >
              {allTopics ? t('Fewer categories') : t('More categories')}
            </button>
          )}
        </div>
      )}
      <div className="mt-3">
        {list.isPending ? (
          <div className="space-y-3 px-5 pb-5">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-10 w-full" />
            ))}
          </div>
        ) : list.isError ? (
          topic === null ? (
            <p className="px-5 pb-5 text-[13px] text-ink-3">{t('Activity is unavailable right now.')}</p>
          ) : (
            <ErrorState className="py-6" message={analyticsErrorMessage(byTopic.error)} onRetry={() => void byTopic.refetch()} />
          )
        ) : !items?.length ? (
          <EmptyState icon={MessagesSquare} title={t('No conversations yet')} description={t('When employees ask the assistant a question, it shows up here.')} />
        ) : (
          <ul className="divide-y divide-line border-t border-line">
            {items.map((a) => (
              <QuestionItem key={a.conversation_id} item={a} />
            ))}
          </ul>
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
              hint={conf ? t('{level} on average', { level: conf.label }) : t('No answers yet')}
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
                  { icon: CircleHelp, label: t('Unresolved questions'), value: o?.unresolved_questions, hint: t('The answer didn’t fully address the question'), tone: 'warn' as const, to: '/flagged?show=unresolved' },
                  { icon: Flag, label: t('Flagged for HR review'), value: o?.hr_reviews, hint: t('May need a person to follow up'), tone: 'danger' as const, to: '/flagged?show=hr' },
                ].map((row) => (
                  <Link key={row.label} to={row.to} className="group flex items-start gap-3 rounded-lg border border-line bg-sunken/60 p-3.5 transition-colors hover:border-line-strong hover:bg-sunken">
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
                        {!loading && row.value != null && ` · ${t('{share} of questions', { share: share(row.value) })}`}
                      </p>
                      <p className="mt-1.5 inline-flex items-center gap-1 text-[12.5px] font-medium text-primary group-hover:underline">
                        {t('View questions')} <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden />
                      </p>
                    </div>
                  </Link>
                ))}
              </div>
            </Card>
          </div>
        </>
      )}

      <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
        <LatestQuestions />

        <div className="space-y-6">
          <StorageCard />
          {role === 'admin' && <TeamCard />}
        </div>
      </div>
    </div>
  );
}
