import { t } from '@/lib/i18n';
import type { CountByLabel } from '@/lib/api/types';
import { formatNumber, humanize } from '@/lib/format';
import { cn } from '@/lib/cn';

/** Ranked horizontal bars, one hue: magnitude only. */
export function RankedBars({ data, limit = 8, unit = /* i18n */ 'questions' }: { data: CountByLabel[]; limit?: number; unit?: string }) {
  const top = data.slice(0, limit);
  const rest = data.slice(limit).reduce((s, d) => s + d.count, 0);
  const rows = rest > 0 ? [...top, { label: t('All other topics'), count: rest }] : top;
  const max = Math.max(...rows.map((r) => r.count), 1);
  const total = data.reduce((s, d) => s + d.count, 0);

  return (
    <ul className="space-y-3">
      {rows.map((r) => (
        <li key={r.label} className="group" title={`${humanize(r.label)}: ${formatNumber(r.count)} ${t(unit)} (${Math.round((r.count / total) * 100)}%)`}>
          <div className="flex items-baseline justify-between gap-3 text-[13.5px]">
            <span className="truncate text-ink-2 group-hover:text-ink">{r.label === 'All other topics' ? r.label : humanize(r.label)}</span>
            {/* A flex row, not inline text: two numbers side by side form one bidi run in Arabic, which would drop the gap between them. */}
            <span className="flex shrink-0 items-baseline gap-1.5 tabular text-ink">
              <span>{formatNumber(r.count)}</span>
              <span className="text-[12px] text-ink-3">{Math.round((r.count / total) * 100)}%</span>
            </span>
          </div>
          <div className="mt-1.5 h-2.5">
            <div className="h-full rounded-e-[4px] bg-violet transition-[width] duration-500 group-hover:bg-primary" style={{ width: `${Math.max((r.count / max) * 100, 1.5)}%` }} />
          </div>
        </li>
      ))}
    </ul>
  );
}

// Diverging poles validated for CVD separation (dataviz validator); neutral is the gray midpoint.
const SENTIMENT: Record<string, { color: string; label: string; order: number; text: string }> = {
  positive: { color: '#16876F', label: /* i18n */ 'Positive', order: 0, text: '#fff' },
  neutral: { color: '#A3A9B4', label: /* i18n */ 'Neutral', order: 1, text: '#18223A' },
  negative: { color: '#C04A2F', label: /* i18n */ 'Negative', order: 2, text: '#fff' },
};
const fallback = { color: '#D5D8DE', label: /* i18n */ 'Unclassified', order: 3, text: '#18223A' };

export function SentimentBar({ data }: { data: CountByLabel[] }) {
  const total = data.reduce((s, d) => s + d.count, 0);
  const parts = data
    .map((d) => {
      const known = SENTIMENT[d.label.toLowerCase()];
      return { ...d, meta: known ? { ...known, label: t(known.label) } : { ...fallback, label: humanize(d.label) } };
    })
    .filter((d) => d.count > 0)
    .sort((a, b) => a.meta.order - b.meta.order);

  const summary = parts.map((p) => `${p.meta.label} ${Math.round((p.count / total) * 100)}%`).join(', ');

  return (
    <div>
      <div className="flex h-7 gap-[2px]" role="img" aria-label={t('Employee sentiment: {summary}', { summary })}>
        {parts.map((p) => {
          const share = (p.count / total) * 100;
          return (
            <div
              key={p.label}
              className="flex items-center rounded-[4px] ps-2 text-[11.5px] font-medium"
              style={{ width: `${share}%`, background: p.meta.color, color: p.meta.text }}
              title={`${p.meta.label}: ${formatNumber(p.count)} (${Math.round(share)}%)`}
            >
              {share >= 12 && `${Math.round(share)}%`}
            </div>
          );
        })}
      </div>
      <ul className="mt-4 flex flex-wrap gap-x-5 gap-y-2">
        {parts.map((p) => (
          <li key={p.label} className="flex items-center gap-2 text-[13px] text-ink-2">
            <span className={cn('h-2.5 w-2.5 rounded-sm')} style={{ background: p.meta.color }} aria-hidden />
            {p.meta.label}
            <span className="tabular text-ink-3">{formatNumber(p.count)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
