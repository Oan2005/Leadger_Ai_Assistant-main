import { t, tNodes } from '@/lib/i18n';
import { useMemo, useState } from 'react';
import { CircleHelp, Clock3, FileText, Flag, Gauge, MessagesSquare, Smile, Tags, Users } from 'lucide-react';
import { cn } from '@/lib/cn';
import { useAnalytics } from '@/lib/queries';
import { formatDuration, formatNumber, formatPercent } from '@/lib/format';
import { PageHeader } from '@/components/layout/PageHeader';
import { ExportButton } from '@/components/ExportButton';
import { ButtonLink } from '@/components/ui/Button';
import { StatTile } from '@/components/charts/StatTile';
import { VolumeChart, fillDays } from '@/components/charts/VolumeChart';
import { RankedBars, SentimentBar } from '@/components/charts/Breakdowns';
import { analyticsErrorMessage } from '@/components/charts/analyticsError';
import { confidenceLevel } from '@/components/assistant/Confidence';
import { Card, CardHeader } from '@/components/ui/Card';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';

const RANGES = [
  { key: '7', label: /* i18n */ '7 days', days: 7 },
  { key: '30', label: /* i18n */ '30 days', days: 30 },
  { key: '90', label: /* i18n */ '90 days', days: 90 },
  { key: 'all', label: /* i18n */ 'All time', days: null },
] as const;

function RangePicker({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <div className="inline-flex rounded-lg border border-line-strong bg-surface p-0.5" role="radiogroup" aria-label={t('Date range')}>
      {RANGES.map((r) => (
        <button
          key={r.key}
          role="radio"
          aria-checked={value === r.key}
          onClick={() => onChange(r.key)}
          className={cn('rounded-md px-2.5 py-1 text-[12.5px] transition-colors', value === r.key ? 'bg-primary text-primary-fg' : 'text-ink-2 hover:text-ink')}
        >
          {t(r.label)}
        </button>
      ))}
    </div>
  );
}

export default function Analytics() {
  const q = useAnalytics();
  const [range, setRange] = useState<string>('30');
  const days = RANGES.find((r) => r.key === range)?.days ?? null;
  const volume = useMemo(() => fillDays(q.data?.questionsOverTime ?? [], days), [q.data, days]);
  const o = q.data?.overview;
  const loading = q.isPending;
  const conf = o?.avg_confidence != null ? confidenceLevel(o.avg_confidence) : null;
  const share = (n?: number) => (o?.total_questions && n != null ? t('{percent} of all questions', { percent: formatPercent(n / o.total_questions) }) : undefined);

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        eyebrow={t('Workspace')}
        title={t('Analytics')}
        description={t('What employees ask, how well the assistant answers, and where your documentation may have gaps. Every conversation is classified automatically.')}
        actions={
          <>
            <ExportButton kind="questions" label={t('Export questions')} />
            <ButtonLink to="/reports/analytics?days=30" target="_blank" rel="noopener" variant="secondary" icon={<FileText className="h-4 w-4" />}>
              {t('PDF report')}
            </ButtonLink>
          </>
        }
      />

      {q.isError ? (
        <Card>
          <ErrorState message={analyticsErrorMessage(q.error)} onRetry={() => void q.refetch()} />
        </Card>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-4 md:grid-cols-3">
            <StatTile label={t('Questions asked')} icon={MessagesSquare} loading={loading} value={formatNumber(o?.total_questions)} hint={t('All time')} />
            <StatTile label={t('Employees asking')} icon={Users} loading={loading} value={formatNumber(o?.active_users)} hint={t('Distinct people who asked')} />
            <StatTile label={t('Average confidence')} icon={Gauge} loading={loading} value={formatPercent(o?.avg_confidence)} hint={conf?.label} />
            <StatTile label={t('Average response time')} icon={Clock3} loading={loading} value={formatDuration(o?.avg_response_time_ms)} hint={t('Question to complete answer')} />
            <StatTile label={t('Unresolved')} icon={CircleHelp} loading={loading} value={formatNumber(o?.unresolved_questions)} hint={share(o?.unresolved_questions)} />
            <StatTile label={t('Flagged for HR review')} icon={Flag} loading={loading} value={formatNumber(o?.hr_reviews)} hint={share(o?.hr_reviews)} />
          </div>

          <Card className="mt-6">
            <CardHeader eyebrow={t('Volume')} title={t('Questions per day')} actions={<RangePicker value={range} onChange={setRange} />} />
            <div className="mt-4">{loading ? <Skeleton className="mx-5 mb-5 h-72" /> : <VolumeChart data={volume} height={280} />}</div>
          </Card>

          <div className="mt-6 grid items-start gap-6 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
            <Card>
              <CardHeader eyebrow={t('Topics')} title={t('What employees ask about')} description={t('All time, by number of questions.')} />
              <div className="px-5 pb-5 pt-5">
                {loading ? (
                  <div className="space-y-4">
                    {Array.from({ length: 5 }).map((_, i) => (
                      <Skeleton key={i} className="h-8 w-full" />
                    ))}
                  </div>
                ) : q.data.topics.length ? (
                  <RankedBars data={q.data.topics} />
                ) : (
                  <EmptyState icon={Tags} title={t('No topics yet')} className="py-6" />
                )}
              </div>
            </Card>

            <Card>
              <CardHeader eyebrow={t('Sentiment')} title={t('How employees feel when asking')} description={t('Based on the tone of each question.')} />
              <div className="px-5 pb-5 pt-5">
                {loading ? (
                  <Skeleton className="h-16 w-full" />
                ) : q.data.sentiment.some((s) => s.count > 0) ? (
                  <SentimentBar data={q.data.sentiment} />
                ) : (
                  <EmptyState icon={Smile} title={t('No sentiment data yet')} className="py-6" />
                )}
                <div className="ledger-rule my-6" />
                <p className="text-[13px] leading-relaxed text-ink-3">
                  {tNodes('Negative questions often point to frustration that a person should follow up on. Pair them with the {flagged} count above.', {
                    flagged: <span className="text-ink-2">{t('Flagged for HR review')}</span>,
                  })}
                </p>
              </div>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
