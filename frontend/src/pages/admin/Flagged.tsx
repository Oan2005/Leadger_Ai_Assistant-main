import { t } from '@/lib/i18n';
import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { BadgeCheck, CircleCheck } from 'lucide-react';
import { useFlagged, useHasFeature } from '@/lib/queries';
import type { FlaggedQuestion } from '@/lib/api/types';
import { formatNumber } from '@/lib/format';
import { cn } from '@/lib/cn';
import { PageHeader } from '@/components/layout/PageHeader';
import { ExportButton } from '@/components/ExportButton';
import { analyticsErrorMessage } from '@/components/charts/analyticsError';
import { QuestionItem } from '@/components/assistant/QuestionItem';
import { Card } from '@/components/ui/Card';
import { Badge } from '@/components/ui/Badge';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { ApprovedAnswerDialog, ApprovedAnswerLink, type ApprovedAnswerDraft } from '@/components/ApprovedAnswerDialog';

type Filter = 'all' | 'unresolved' | 'hr';
const FILTERS: Filter[] = ['all', 'unresolved', 'hr'];
const FILTER_LABEL: Record<Filter, string> = { all: /* i18n */ 'All', unresolved: /* i18n */ 'Unresolved', hr: /* i18n */ 'Flagged for HR review' };
const MATCHES: Record<Filter, (q: FlaggedQuestion) => boolean> = {
  all: () => true,
  unresolved: (q) => q.unresolved,
  hr: (q) => q.needs_hr_review,
};

/** The questions behind the overview's "Unresolved" and "Flagged for HR review" counts. The filter lives in
 * the URL (?show=unresolved | hr) so the overview can link straight to either list. */
export default function Flagged() {
  const flagged = useFlagged();
  const canApprove = useHasFeature('approved_answers') === true;
  const [draft, setDraft] = useState<ApprovedAnswerDraft | null>(null);
  const [params, setParams] = useSearchParams();
  const param = params.get('show');
  const filter: Filter = param === 'unresolved' || param === 'hr' ? param : 'all';

  const items = useMemo(() => flagged.data?.questions ?? [], [flagged.data]);
  const shown = items.filter(MATCHES[filter]);
  const limit = flagged.data?.limit;

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        eyebrow={t('Workspace')}
        title={t('Flagged questions')}
        description={t('Questions the assistant couldn’t fully answer, or that may need a person to follow up. Classified automatically after each conversation.')}
        actions={<ExportButton kind="questions" query={{ filter: 'flagged' }} />}
      />

      <div role="group" aria-label={t('Filter questions')} className="mb-4 inline-flex flex-wrap gap-0.5 rounded-lg border border-line bg-sunken p-0.5">
        {FILTERS.map((f) => {
          const active = filter === f;
          return (
            <button
              key={f}
              type="button"
              aria-pressed={active}
              onClick={() => setParams(f === 'all' ? {} : { show: f }, { replace: true })}
              className={cn(
                'inline-flex h-8 items-center gap-2 rounded-md px-3 text-[13px] font-medium transition-colors',
                active ? 'bg-surface text-ink shadow-card' : 'text-ink-3 hover:text-ink',
              )}
            >
              {t(FILTER_LABEL[f])}
              {flagged.isSuccess && (
                <span className={cn('tabular text-[12px]', active ? 'text-ink-2' : 'text-ink-3')}>{formatNumber(items.filter(MATCHES[f]).length)}</span>
              )}
            </button>
          );
        })}
      </div>

      <Card>
        {flagged.isPending ? (
          <div className="space-y-3 p-5" aria-busy="true" aria-label={t('Loading questions')}>
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-20 w-full" />
            ))}
          </div>
        ) : flagged.isError ? (
          <ErrorState message={analyticsErrorMessage(flagged.error)} onRetry={() => void flagged.refetch()} />
        ) : shown.length === 0 ? (
          <EmptyState icon={CircleCheck} title={t('Nothing needs attention')} description={t('Questions that were not fully answered or need HR will appear here.')} />
        ) : (
          <ul className="divide-y divide-line">
            {shown.map((q) => (
              <QuestionItem
                key={q.conversation_id}
                item={q}
                flags={
                  <>
                    {q.unresolved && <Badge tone="warn">{t('Unresolved')}</Badge>}
                    {q.needs_hr_review && <Badge tone="danger">{t('HR review')}</Badge>}
                    {q.missing_document && <Badge>{t('Document may be missing')}</Badge>}
                  </>
                }
                actions={
                  q.approved_answer_id ? (
                    <ApprovedAnswerLink answerId={q.approved_answer_id} />
                  ) : (
                    canApprove &&
                    q.question && (
                      <button
                        type="button"
                        onClick={() =>
                          setDraft({
                            questions: [q.question],
                            // Start from the assistant's answer when it was partly right; otherwise from nothing.
                            answer: q.confidence != null && q.confidence >= 0.4 ? q.answer : '',
                            source_conversation_id: q.conversation_id,
                          })
                        }
                        className="inline-flex items-center gap-1 text-[12.5px] font-medium text-primary underline-offset-4 hover:underline"
                      >
                        <BadgeCheck className="h-3.5 w-3.5" aria-hidden />
                        {t('Write approved answer')}
                      </button>
                    )
                  )
                }
              />
            ))}
          </ul>
        )}
      </Card>
      {limit != null && items.length >= limit && (
        <p className="mt-3 text-[12.5px] text-ink-3">{t('Showing the {n} most recent.', { n: formatNumber(limit) })}</p>
      )}
      <ApprovedAnswerDialog open={draft !== null} onOpenChange={(o) => !o && setDraft(null)} draft={draft} />
    </div>
  );
}
