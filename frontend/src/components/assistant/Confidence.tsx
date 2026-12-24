import { t } from '@/lib/i18n';
import { BadgeCheck } from 'lucide-react';
import { cn } from '@/lib/cn';
import { formatDate } from '@/lib/format';
import { Badge } from '@/components/ui/Badge';

export interface ConfidenceLevel {
  level: 1 | 2 | 3;
  label: string;
  hint: string;
  tone: 'accent' | 'warn' | 'neutral';
}

// Bands follow the scale the assistant is instructed to use in app/RAG/vector_database/llm_response/LLM.py.
export function confidenceLevel(c: number): ConfidenceLevel {
  if (c >= 0.7) return { level: 3, label: t('Well supported'), hint: t('Clearly backed by your company’s documents.'), tone: 'accent' };
  if (c >= 0.4) return { level: 2, label: t('Partly supported'), hint: t('Some details may need confirming with HR.'), tone: 'warn' };
  return { level: 1, label: t('Not found in documents'), hint: t('Your company’s documents may not cover this. Consider contacting HR.'), tone: 'neutral' };
}

const fill = { accent: 'bg-accent', warn: 'bg-warn', neutral: 'bg-ink-3' };
const text = { accent: 'text-accent', warn: 'text-warn', neutral: 'text-ink-3' };

export function ConfidenceIndicator({ value }: { value: number }) {
  const c = confidenceLevel(value);
  return (
    <span className="inline-flex items-center gap-2" title={t('{hint} ({percent}% confidence)', { hint: c.hint, percent: Math.round(value * 100) })}>
      <span className="flex items-end gap-[3px]" aria-hidden>
        {[1, 2, 3].map((n) => (
          <span key={n} className={cn('w-[3px] rounded-full', n === 1 ? 'h-2' : n === 2 ? 'h-2.5' : 'h-3', n <= c.level ? fill[c.tone] : 'bg-ink/10')} />
        ))}
      </span>
      <span className={cn('text-[12px] font-medium', text[c.tone])}>{c.label}</span>
      <span className="sr-only">. {c.hint}</span>
    </span>
  );
}

/** Shown instead of the confidence level when the answer is one HR wrote and approved. */
export function ApprovedIndicator({ updatedAt }: { updatedAt: string | null }) {
  const hint = updatedAt
    ? t('Your HR team wrote this answer. Last updated {date}.', { date: formatDate(updatedAt) })
    : t('Your HR team wrote this answer.');
  return (
    <span className="inline-flex items-center gap-1.5" title={hint}>
      <BadgeCheck className="h-3.5 w-3.5 text-accent" aria-hidden />
      <span className="text-[12px] font-medium text-accent">{t('Approved by HR')}</span>
      <span className="sr-only">. {hint}</span>
    </span>
  );
}

/** The same three levels as a coloured label for admins and HR: green, amber, and red where employees see
 * a neutral grey, because a question the documents don't cover is something for them to act on. */
export function SupportBadge({ value }: { value: number }) {
  const c = confidenceLevel(value);
  return (
    <span title={t('{hint} ({percent}% confidence)', { hint: c.hint, percent: Math.round(value * 100) })} className="shrink-0">
      <Badge tone={c.tone === 'neutral' ? 'danger' : c.tone} dot>
        {c.label}
      </Badge>
    </span>
  );
}
