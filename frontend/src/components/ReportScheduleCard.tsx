import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { CalendarClock } from 'lucide-react';
import { useI18n, locale } from '@/lib/i18n';
import { notificationsApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import { qk, useHasFeature, useReportSchedule } from '@/lib/queries';
import { Card, CardHeader } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Field, Select } from '@/components/ui/Field';
import { Skeleton, ErrorState } from '@/components/ui/Feedback';
import { useToast } from '@/components/ui/Toast';
import { UpgradeNotice } from '@/components/UpgradeNotice';

const browserZone = (() => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
})();

/** Every IANA zone the browser knows (the server checks the name again), with UTC first. */
function timeZones(): string[] {
  const supported = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf?.('timeZone') ?? [];
  const zones = new Set([...supported, browserZone]);
  zones.delete('UTC');
  return ['UTC', ...[...zones].sort()];
}

/** "GMT+3" for a zone now, or '' where the browser can't say. */
function offsetLabel(zone: string): string {
  try {
    const parts = new Intl.DateTimeFormat('en', { timeZone: zone, timeZoneName: 'shortOffset' } as Intl.DateTimeFormatOptions).formatToParts(new Date());
    return parts.find((p) => p.type === 'timeZoneName')?.value ?? '';
  } catch {
    return '';
  }
}

/** ISO weekday (1 = Monday ... 7 = Sunday) in the interface language. 2024-01-01 was a Monday. */
const weekdayName = (isoDay: number) =>
  new Intl.DateTimeFormat(locale(), { weekday: 'long', timeZone: 'UTC' }).format(new Date(Date.UTC(2024, 0, isoDay)));

/** Company settings: the day and time zone the weekly HR report goes out in (admins, Pro and Max). */
export function ReportScheduleCard({ className }: { className?: string }) {
  const { t, lang } = useI18n();
  const qc = useQueryClient();
  const toast = useToast();
  const hasFeature = useHasFeature('weekly_report');
  const schedule = useReportSchedule(hasFeature === true);
  const [day, setDay] = useState(1);
  const [zone, setZone] = useState(browserZone);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // A company that never chose a zone is on UTC; suggest the browser's zone until it's saved.
  useEffect(() => {
    if (!schedule.data) return;
    setDay(schedule.data.report_day);
    setZone(schedule.data.timezone ?? browserZone);
  }, [schedule.data]);

  const zoneOptions = useMemo(() => timeZones().map((z) => ({ value: z, label: `${z.replace(/_/g, ' ')}${offsetLabel(z) ? ` (${offsetLabel(z)})` : ''}` })), []);
  const days = useMemo(() => [1, 2, 3, 4, 5, 6, 7].map((d) => ({ value: d, label: weekdayName(d) })), [lang]);

  if (hasFeature === false) {
    return (
      <UpgradeNotice
        compact
        className={className}
        title={t('Weekly HR report emails are part of the Pro and Max plans')}
        description={t('Get a summary of what your team asked, what went unanswered and which documents need a review, every week.')}
      />
    );
  }

  const header = (
    <CardHeader
      title={t('Weekly HR report')}
      description={t('Emailed at {hour} on this day to admins and HR members who haven’t turned it off in their profile.', { hour: '08:00' })}
    />
  );

  if (hasFeature === undefined || schedule.isPending) {
    return (
      <Card className={className}>
        {header}
        <div className="grid gap-4 p-5 sm:grid-cols-2">
          <Skeleton className="h-10" />
          <Skeleton className="h-10" />
        </div>
      </Card>
    );
  }

  if (schedule.isError) {
    return (
      <Card className={className}>
        {header}
        <ErrorState message={errorMessage(schedule.error)} onRetry={() => schedule.refetch()} />
      </Card>
    );
  }

  const saved = schedule.data;
  const savedZone = saved.timezone ?? 'UTC';
  const dirty = day !== saved.report_day || zone !== savedZone;
  const next = new Intl.DateTimeFormat(locale(), { dateStyle: 'full', timeStyle: 'short', timeZone: savedZone }).format(new Date(saved.next_send_at));

  async function save(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const updated = await notificationsApi.saveSchedule({ report_day: day, timezone: zone === 'UTC' ? null : zone });
      qc.setQueryData(qk.reportSchedule, updated);
      toast.success('Report schedule saved');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card className={className}>
      {header}
      <form onSubmit={save} noValidate className="px-5 pb-5 pt-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t('Day')}>
            {(p) => (
              <Select {...p} value={day} onChange={(e) => setDay(Number(e.target.value))}>
                {days.map((d) => (
                  <option key={d.value} value={d.value}>
                    {d.label}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field
            label={t('Time zone')}
            error={error}
            hint={saved.timezone === null && zone !== 'UTC' ? t('Not set yet, so reports go out on UTC time. Save to use this zone.') : undefined}
          >
            {(p) => (
              <Select {...p} value={zone} onChange={(e) => setZone(e.target.value)} dir="ltr">
                {zoneOptions.map((z) => (
                  <option key={z.value} value={z.value}>
                    {z.label}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </div>
        <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <p className="flex items-start gap-2 text-[13px] text-ink-2">
            <CalendarClock className="mt-0.5 h-4 w-4 shrink-0 text-ink-3" aria-hidden />
            <span>
              {t('Next report: {when}', { when: next })} <bdi className="text-ink-3">({savedZone.replace(/_/g, ' ')})</bdi>
            </span>
          </p>
          <Button type="submit" loading={saving} disabled={!dirty}>
            {t('Save schedule')}
          </Button>
        </div>
      </form>
    </Card>
  );
}
