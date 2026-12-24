import { t, tNodes } from '@/lib/i18n';
import { useMemo, useState } from 'react';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipProps } from 'recharts';
import { BarChart3 } from 'lucide-react';
import type { DailyCount } from '@/lib/api/types';
import { formatDate, formatNumber } from '@/lib/format';
import { EmptyState } from '@/components/ui/Feedback';

// Hex mirrors of the --primary / --line / --ink-3 tokens (SVG attributes can't read CSS variables reliably).
const BAR = '#1E2B57';
const GRID = '#E6E2D8';
const TICK = { fill: '#707788', fontSize: 11, fontFamily: 'IBM Plex Mono' };

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

/** Fills days with no questions so the time axis stays continuous. */
export function fillDays(rows: DailyCount[], days: number | null): DailyCount[] {
  const byDate = new Map(rows.map((r) => [r.date, r.count]));
  const end = new Date();
  end.setHours(0, 0, 0, 0);
  let start: Date;
  if (days) {
    start = new Date(end);
    start.setDate(start.getDate() - (days - 1));
  } else {
    if (!rows.length) return [];
    start = new Date(`${rows.map((r) => r.date).sort()[0]}T00:00:00`);
  }
  const out: DailyCount[] = [];
  for (const d = new Date(start); d <= end; d.setDate(d.getDate() + 1)) {
    const key = iso(d);
    out.push({ date: key, count: byDate.get(key) ?? 0 });
  }
  return out;
}

function TooltipBox({ active, payload }: TooltipProps<number, string>) {
  if (!active || !payload?.length) return null;
  const p = payload[0].payload as DailyCount;
  return (
    <div className="rounded-lg border border-line bg-surface px-3 py-2 shadow-pop">
      <p className="font-mono text-2xs text-ink-3">{formatDate(p.date, { weekday: 'short', month: 'short', day: 'numeric' })}</p>
      <p className="mt-0.5 text-[13.5px] text-ink">
        <span className="me-1.5 inline-block h-2 w-2 rounded-sm align-middle" style={{ background: BAR }} aria-hidden />
        <span className="font-semibold">{formatNumber(p.count)}</span> {p.count === 1 ? 'question' : 'questions'}
      </p>
    </div>
  );
}

export function VolumeChart({ data, height = 240 }: { data: DailyCount[]; height?: number }) {
  const [showTable, setShowTable] = useState(false);
  const total = useMemo(() => data.reduce((s, d) => s + d.count, 0), [data]);
  const peak = useMemo(() => data.reduce((m, d) => (d.count > m.count ? d : m), data[0] ?? { date: '', count: 0 }), [data]);

  if (!data.length || total === 0) {
    return <EmptyState icon={BarChart3} title={t('No questions in this period')} description={t('Daily question volume appears here once employees start using the assistant.')} className="py-10" />;
  }

  const tickEvery = Math.max(1, Math.ceil(data.length / 7));

  return (
    <div>
      <div className="flex flex-wrap items-baseline gap-x-6 gap-y-1 px-5">
        <p className="text-[13px] text-ink-3">
          {tNodes('{count} questions', { count: <span className="text-[20px] font-semibold text-ink">{formatNumber(total)}</span> })}
        </p>
        {peak.count > 0 && (
          <p className="text-[12.5px] text-ink-3">
            {tNodes('Busiest day: {day} ({count})', {
              day: <span className="text-ink-2">{formatDate(peak.date, { month: 'short', day: 'numeric' })}</span>,
              count: formatNumber(peak.count),
            })}
          </p>
        )}
      </div>
      <div className="mt-3 px-2" style={{ height }} role="img" aria-label={t('Questions per day: {total} in total, peaking at {peak} on {date}.', { total: formatNumber(total), peak: formatNumber(peak.count), date: formatDate(peak.date) })}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }} barCategoryGap={data.length > 45 ? 1 : '28%'}>
            <CartesianGrid vertical={false} stroke={GRID} strokeWidth={1} />
            <XAxis
              dataKey="date"
              tickLine={false}
              axisLine={{ stroke: GRID }}
              tick={TICK}
              interval={tickEvery - 1}
              tickFormatter={(d: string) => formatDate(d, { month: 'short', day: 'numeric' })}
              minTickGap={8}
            />
            <YAxis allowDecimals={false} tickLine={false} axisLine={false} tick={TICK} width={36} />
            <Tooltip content={<TooltipBox />} cursor={{ fill: 'rgba(24, 34, 58, 0.04)' }} />
            <Bar dataKey="count" fill={BAR} radius={[4, 4, 0, 0]} maxBarSize={24} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <div className="px-5 pb-4 print:hidden">
        <button onClick={() => setShowTable((s) => !s)} className="text-[12.5px] text-ink-3 underline-offset-4 hover:text-ink hover:underline" aria-expanded={showTable}>
          {showTable ? t('Hide data table') : t('View as table')}
        </button>
        {showTable && (
          <div className="mt-3 max-h-56 overflow-y-auto rounded-lg border border-line">
            <table className="w-full text-[13px]">
              <thead className="sticky top-0 bg-sunken">
                <tr>
                  <th className="px-3 py-2 text-start font-mono text-2xs uppercase tracking-[0.1em] text-ink-3">{t('Date')}</th>
                  <th className="px-3 py-2 text-end font-mono text-2xs uppercase tracking-[0.1em] text-ink-3">{t('Questions')}</th>
                </tr>
              </thead>
              <tbody>
                {[...data].reverse().filter((d) => d.count > 0).map((d) => (
                  <tr key={d.date} className="border-t border-line">
                    <td className="px-3 py-1.5 text-ink-2">{formatDate(d.date, { dateStyle: 'medium' })}</td>
                    <td className="px-3 py-1.5 text-end tabular text-ink">{formatNumber(d.count)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
