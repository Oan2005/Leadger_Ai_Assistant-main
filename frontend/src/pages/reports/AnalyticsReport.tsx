import { t } from '@/lib/i18n';
import { useMemo, type ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowLeft, Printer } from 'lucide-react';
import { useCurrentUser } from '@/lib/auth/AuthProvider';
import { errorMessage } from '@/lib/api/client';
import { companyName } from '@/lib/storage';
import { useAnalytics, useFlagged, useHasFeature, useNamespace, usePolicyGaps } from '@/lib/queries';
import { formatDate, formatDuration, formatNumber, formatPercent, humanize } from '@/lib/format';
import { VolumeChart, fillDays } from '@/components/charts/VolumeChart';
import { RankedBars, SentimentBar } from '@/components/charts/Breakdowns';
import { PeriodPicker, parsePeriod, periodParam, type Period } from '@/components/PeriodPicker';
import { UpgradeNotice } from '@/components/UpgradeNotice';
import { Button } from '@/components/ui/Button';
import { ErrorState, Skeleton } from '@/components/ui/Feedback';
import { topicLabel } from '@/pages/admin/PolicyGaps';

const FLAGGED_ROWS = 10;
const GAP_ROWS = 8;

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="report-section mt-8">
      <h2 className="mb-3 border-b border-line pb-1.5 font-sans text-[13px] font-semibold uppercase tracking-[0.08em] text-ink-2">{title}</h2>
      {children}
    </section>
  );
}

function Kpi({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border border-line px-4 py-3">
      <p className="text-[12px] text-ink-3">{label}</p>
      <p className="mt-1 font-serif text-[24px] leading-none text-ink tabular">{value}</p>
      {hint && <p className="mt-1 text-[11.5px] text-ink-3">{hint}</p>}
    </div>
  );
}

function periodLabel(days: Period, now: Date): string {
  if (days === null) return t('All time, up to {date}', { date: formatDate(now.toISOString()) });
  const start = new Date(now.getTime() - days * 86_400_000);
  return t('{from} – {to}', { from: formatDate(start.toISOString()), to: formatDate(now.toISOString()) });
}

/** The printable analytics report: the browser's print dialog saves it as a PDF (Arabic included). */
export default function AnalyticsReport() {
  const { user } = useCurrentUser();
  const [params, setParams] = useSearchParams();
  const days = parsePeriod(params.get('days'), 30);
  const included = useHasFeature('exports');
  const analytics = useAnalytics(days);
  const gaps = usePolicyGaps(days, included !== false);
  const flagged = useFlagged();
  const namespace = useNamespace();
  const now = useMemo(() => new Date(), []);

  const company = companyName.get(user.company_id) ?? namespace.data ?? '';
  const since = days === null ? null : now.getTime() - days * 86_400_000;
  const flaggedRows = useMemo(
    () => (flagged.data?.questions ?? []).filter((q) => since === null || new Date(q.created_at).getTime() >= since).slice(0, FLAGGED_ROWS),
    [flagged.data, since],
  );
  const volume = useMemo(() => fillDays(analytics.data?.questionsOverTime ?? [], days), [analytics.data, days]);
  const report = analytics.data;
  const o = report?.overview;
  const ready = analytics.isSuccess && !gaps.isPending && !flagged.isPending;

  const setDays = (d: Period) => setParams({ days: periodParam(d) }, { replace: true });

  if (included === false) {
    return (
      <div className="mx-auto max-w-xl px-4 py-16">
        <UpgradeNotice title={t('PDF reports are part of the Pro and Max plans')} description={t('Download a summary of questions, topics and missing policies to share with your team.')} />
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-canvas print:bg-white">
      <div className="sticky top-0 z-10 border-b border-line bg-surface/95 backdrop-blur print:hidden">
        <div className="mx-auto flex max-w-[210mm] flex-wrap items-center justify-between gap-3 px-4 py-3">
          <Link to="/analytics" className="inline-flex items-center gap-1.5 text-[13px] text-ink-2 hover:text-ink">
            <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden /> {t('Back to Analytics')}
          </Link>
          <div className="flex flex-wrap items-center gap-3">
            <PeriodPicker value={days} onChange={setDays} />
            <Button icon={<Printer className="h-4 w-4" />} disabled={!ready} onClick={() => window.print()}>
              {t('Save as PDF')}
            </Button>
          </div>
        </div>
        <p className="mx-auto max-w-[210mm] px-4 pb-2 text-[12px] text-ink-3">{t('In the print window, choose “Save as PDF” as the destination.')}</p>
      </div>

      <article className="report-sheet mx-auto my-6 max-w-[210mm] rounded-lg bg-surface px-10 py-10 shadow-card print:my-0 print:max-w-none print:rounded-none print:p-0 print:shadow-none">
        <header className="flex items-start justify-between gap-6 border-b-2 border-ink pb-4">
          <div>
            <p className="eyebrow">{t('Leadger report')}</p>
            <h1 className="mt-1 text-[26px] leading-tight text-ink">{t('HR assistant activity')}</h1>
            {company && <p className="mt-1 text-[14px] text-ink-2">{company}</p>}
          </div>
          <div className="text-end text-[12.5px] text-ink-3">
            <p className="font-medium text-ink-2">{periodLabel(days, now)}</p>
            <p className="mt-0.5">{t('Generated {date}', { date: formatDate(now.toISOString(), { dateStyle: 'medium', timeStyle: 'short' }) })}</p>
          </div>
        </header>

        {analytics.isError ? (
          <ErrorState className="py-10" message={errorMessage(analytics.error)} onRetry={() => void analytics.refetch()} />
        ) : !report || !o ? (
          <div className="mt-8 space-y-4">
            <Skeleton className="h-24 w-full" />
            <Skeleton className="h-64 w-full" />
          </div>
        ) : (
          <>
            <Section title={t('Summary')}>
              <div className="grid grid-cols-3 gap-3">
                <Kpi label={t('Questions asked')} value={formatNumber(o.total_questions)} />
                <Kpi label={t('Employees asking')} value={formatNumber(o.active_users)} />
                <Kpi label={t('Average confidence')} value={formatPercent(o.avg_confidence)} />
                <Kpi label={t('Average response time')} value={formatDuration(o.avg_response_time_ms)} />
                <Kpi
                  label={t('Unresolved')}
                  value={formatNumber(o.unresolved_questions)}
                  hint={o.total_questions ? t('{percent} of all questions', { percent: formatPercent(o.unresolved_questions / o.total_questions) }) : undefined}
                />
                <Kpi
                  label={t('Flagged for HR review')}
                  value={formatNumber(o.hr_reviews)}
                  hint={o.total_questions ? t('{percent} of all questions', { percent: formatPercent(o.hr_reviews / o.total_questions) }) : undefined}
                />
              </div>
            </Section>

            {volume.length > 0 && (
              <Section title={t('Questions per day')}>
                <VolumeChart data={volume} height={200} />
              </Section>
            )}

            <div className="grid grid-cols-2 gap-8">
              <Section title={t('What employees ask about')}>
                {report.topics.length ? <RankedBars data={report.topics} limit={6} /> : <p className="text-[13px] text-ink-3">{t('No topics yet')}</p>}
              </Section>
              <Section title={t('How employees feel when asking')}>
                {report.sentiment.some((s) => s.count > 0) ? (
                  <SentimentBar data={report.sentiment} />
                ) : (
                  <p className="text-[13px] text-ink-3">{t('No sentiment data yet')}</p>
                )}
              </Section>
            </div>

            <Section title={t('Missing policies')}>
              {gaps.data && gaps.data.gaps.length > 0 ? (
                <table className="w-full text-[13px]">
                  <thead>
                    <tr className="text-start text-[11.5px] uppercase tracking-[0.06em] text-ink-3">
                      <th className="pb-2 text-start font-medium">{t('Topic')}</th>
                      <th className="pb-2 text-end font-medium">{t('Questions')}</th>
                      <th className="pb-2 text-end font-medium">{t('People')}</th>
                      <th className="pb-2 ps-6 text-start font-medium">{t('Example question')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {gaps.data.gaps.slice(0, GAP_ROWS).map((g) => (
                      <tr key={g.topic} className="border-t border-line align-top">
                        <td className="py-2 font-medium text-ink">{topicLabel(g.topic)}</td>
                        <td className="py-2 text-end tabular">{formatNumber(g.questions)}</td>
                        <td className="py-2 text-end tabular">{formatNumber(g.people)}</td>
                        <td className="py-2 ps-6 text-ink-2">
                          <p dir="auto">{g.samples[0]?.question ?? '—'}</p>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <p className="text-[13px] text-ink-3">{gaps.isError ? errorMessage(gaps.error) : t('No missing policies found in this period.')}</p>
              )}
            </Section>

            <Section title={t('Recent flagged questions')}>
              {flaggedRows.length > 0 ? (
                <table className="w-full text-[13px]">
                  <thead>
                    <tr className="text-[11.5px] uppercase tracking-[0.06em] text-ink-3">
                      <th className="pb-2 text-start font-medium">{t('Date')}</th>
                      <th className="pb-2 text-start font-medium">{t('Topic')}</th>
                      <th className="pb-2 text-start font-medium">{t('Question')}</th>
                      <th className="pb-2 text-start font-medium">{t('Why')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {flaggedRows.map((q) => (
                      <tr key={q.conversation_id} className="border-t border-line align-top">
                        <td className="whitespace-nowrap py-2 pe-4 text-ink-3">{formatDate(q.created_at)}</td>
                        <td className="whitespace-nowrap py-2 pe-4 text-ink-2">{q.topic ? humanize(q.topic) : '—'}</td>
                        <td className="py-2 pe-4 text-ink">
                          <p dir="auto">{q.question.length > 160 ? `${q.question.slice(0, 157)}…` : q.question}</p>
                        </td>
                        <td className="whitespace-nowrap py-2 text-ink-3">
                          {[q.unresolved && t('Unresolved'), q.needs_hr_review && t('HR review')].filter(Boolean).join(' · ')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <p className="text-[13px] text-ink-3">{flagged.isError ? errorMessage(flagged.error) : t('No flagged questions in this period.')}</p>
              )}
            </Section>
          </>
        )}

        <footer className="mt-10 border-t border-line pt-3 text-[11.5px] text-ink-3">
          {t('Generated by Leadger. Topics, sentiment and flags are classified automatically and may contain mistakes.')}
        </footer>
      </article>
    </div>
  );
}
