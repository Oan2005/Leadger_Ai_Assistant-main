import { useMemo } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, CircleHelp, Clock3, FileUp, Flag, Gauge, MessagesSquare, UserPlus, Users } from 'lucide-react';
import { useCurrentUser } from '@/lib/auth/AuthProvider';
import { useDashboard, usePeople } from '@/lib/queries';
import { firstName, formatDate, formatDuration, formatNumber, formatPercent, formatRelative, greeting, humanize } from '@/lib/format';
import { normalizeRole, ROLE_LABEL } from '@/lib/roles';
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

function TeamCard() {
  const people = usePeople();
  const counts = useMemo(() => {
    const c = { admin: 0, hr: 0, employee: 0 };
    (people.data ?? []).forEach((m) => c[normalizeRole(m.role)]++);
    return c;
  }, [people.data]);

  return (
    <Card>
      <CardHeader eyebrow="Team" title="People" actions={<Link to="/people" className="text-[13px] text-primary hover:underline">Manage</Link>} />
      <div className="px-5 pb-5 pt-4">
        {people.isPending ? (
          <Skeleton className="h-16 w-full" />
        ) : people.isError ? (
          <p className="text-[13px] text-ink-3">Team details are unavailable right now.</p>
        ) : (
          <>
            <p className="text-[28px] font-semibold leading-none text-ink">{formatNumber(people.data.length)}</p>
            <p className="mt-1 text-[12.5px] text-ink-3">members with access</p>
            <dl className="mt-4 grid grid-cols-3 gap-2 border-t border-line pt-4 text-center">
              {(['admin', 'hr', 'employee'] as const).map((r) => (
                <div key={r}>
                  <dd className="font-semibold text-ink tabular">{counts[r]}</dd>
                  <dt className="text-2xs text-ink-3">{ROLE_LABEL[r]}</dt>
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
        description="Here’s how your team is using the HR assistant."
        actions={
          role === 'admin' && (
            <>
              <ButtonLink to="/people" variant="secondary" icon={<UserPlus className="h-4 w-4" />}>
                Invite people
              </ButtonLink>
              <ButtonLink to="/documents" icon={<FileUp className="h-4 w-4" />}>
                Upload documents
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
            <StatTile label="Questions asked" icon={MessagesSquare} loading={loading} value={formatNumber(o?.total_questions)} hint="All time" />
            <StatTile label="Employees asking" icon={Users} loading={loading} value={formatNumber(o?.active_users)} hint="Asked at least one question" />
            <StatTile
              label="Average confidence"
              icon={Gauge}
              loading={loading}
              value={formatPercent(o?.avg_confidence)}
              hint={conf ? `${conf.label} on average` : 'No answers yet'}
            />
            <StatTile label="Average response time" icon={Clock3} loading={loading} value={formatDuration(o?.avg_response_time_ms)} hint="From question to complete answer" />
          </div>

          <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
            <Card>
              <CardHeader
                eyebrow="Last 30 days"
                title="Questions per day"
                actions={<Link to="/analytics" className="inline-flex items-center gap-1 text-[13px] text-primary hover:underline">Analytics <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" /></Link>}
              />
              <div className="mt-4">{loading ? <Skeleton className="mx-5 mb-5 h-60" /> : <VolumeChart data={volume} />}</div>
            </Card>

            <Card>
              <CardHeader eyebrow="Needs attention" title="Answer quality" description="Classified automatically after each conversation." />
              <div className="space-y-3 px-5 pb-5 pt-4">
                {[
                  { icon: CircleHelp, label: 'Unresolved questions', value: o?.unresolved_questions, hint: 'The answer didn’t fully address the question', tone: 'warn' as const },
                  { icon: Flag, label: 'Flagged for HR review', value: o?.hr_reviews, hint: 'May need a person to follow up', tone: 'danger' as const },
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
          <CardHeader eyebrow="Recent activity" title="Latest questions" description="The ten most recent conversations and their topic." />
          <div className="mt-3">
            {loading ? (
              <div className="space-y-3 px-5 pb-5">
                {Array.from({ length: 4 }).map((_, i) => (
                  <Skeleton key={i} className="h-10 w-full" />
                ))}
              </div>
            ) : dash.isError ? (
              <p className="px-5 pb-5 text-[13px] text-ink-3">Activity is unavailable right now.</p>
            ) : !dash.data.recentActivity.length ? (
              <EmptyState icon={MessagesSquare} title="No conversations yet" description="When employees ask the assistant a question, it shows up here." />
            ) : (
              <ul className="divide-y divide-line border-t border-line">
                {dash.data.recentActivity.map((a) => (
                  <li key={a.conversation_id} className="flex items-center gap-3 px-5 py-3">
                    <Avatar name={a.employee} size="sm" />
                    <p className="min-w-0 flex-1 truncate text-[14px] text-ink-2">
                      <span className="font-medium text-ink">{a.employee}</span> asked about
                    </p>
                    <Badge tone="violet">{humanize(a.topic)}</Badge>
                    <time dateTime={a.created_at} className="hidden w-24 shrink-0 text-end font-mono text-2xs text-ink-3 sm:block" title={formatDate(a.created_at, { dateStyle: 'medium', timeStyle: 'short' })}>
                      {formatRelative(a.created_at)}
                    </time>
                  </li>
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
