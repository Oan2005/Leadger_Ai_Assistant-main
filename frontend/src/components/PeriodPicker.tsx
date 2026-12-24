import { t } from '@/lib/i18n';
import { cn } from '@/lib/cn';

/** Periods in days; null is all time. */
export const PERIODS = [
  { days: 30, label: /* i18n */ '30 days' },
  { days: 90, label: /* i18n */ '90 days' },
  { days: 365, label: /* i18n */ '12 months' },
  { days: null, label: /* i18n */ 'All time' },
] as const;

export type Period = (typeof PERIODS)[number]['days'];

/** `?days=` as a period: a listed number, "all" for all time, else the fallback. */
export function parsePeriod(value: string | null, fallback: Period = 90): Period {
  if (value === 'all') return null;
  return PERIODS.find((p) => p.days !== null && String(p.days) === value)?.days ?? fallback;
}

export const periodParam = (days: Period) => (days === null ? 'all' : String(days));

export function PeriodPicker({ value, onChange, className }: { value: Period; onChange: (days: Period) => void; className?: string }) {
  return (
    <div className={cn('inline-flex rounded-lg border border-line-strong bg-surface p-0.5', className)} role="radiogroup" aria-label={t('Period')}>
      {PERIODS.map((p) => (
        <button
          key={String(p.days)}
          role="radio"
          aria-checked={value === p.days}
          onClick={() => onChange(p.days)}
          className={cn('rounded-md px-2.5 py-1 text-[12.5px] transition-colors', value === p.days ? 'bg-primary text-primary-fg' : 'text-ink-2 hover:text-ink')}
        >
          {t(p.label)}
        </button>
      ))}
    </div>
  );
}
