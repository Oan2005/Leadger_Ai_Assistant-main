import { useEffect, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { CalendarCheck2, CalendarClock } from 'lucide-react';
import { t, tNodes } from '@/lib/i18n';
import { cn } from '@/lib/cn';
import { documentsApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import type { CompanyDocument, DocumentReview } from '@/lib/api/types';
import { qk } from '@/lib/queries';
import { formatDate } from '@/lib/format';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Dialog } from '@/components/ui/Dialog';
import { Field, Input } from '@/components/ui/Field';
import { useToast } from '@/components/ui/Toast';

/** Reminders go out this many days before the date (DUE_SOON_DAYS in notifications_crud.py). */
const DUE_SOON_DAYS = 30;
const MAX_YEARS_AHEAD = 10;

/** A local calendar date as YYYY-MM-DD. */
const isoDay = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

/** Today plus `months`, kept on the last day of a shorter month (31 Jan + 1 month = 28/29 Feb). */
function monthsFromToday(months: number): string {
  const now = new Date();
  const target = new Date(now.getFullYear(), now.getMonth() + months, 1);
  const lastDay = new Date(target.getFullYear(), target.getMonth() + 1, 0).getDate();
  target.setDate(Math.min(now.getDate(), lastDay));
  return isoDay(target);
}

export type ReviewStage = 'overdue' | 'due_soon' | null;

/** Whether a ready document's review is due, as the reminder emails count it. */
export function reviewStage(doc: Pick<CompanyDocument, 'status' | 'review_by'>, today = isoDay(new Date())): ReviewStage {
  if (doc.status !== 'ready' || !doc.review_by) return null;
  if (doc.review_by <= today) return 'overdue';
  const soon = new Date(`${today}T00:00:00`);
  soon.setDate(soon.getDate() + DUE_SOON_DAYS);
  return doc.review_by <= isoDay(soon) ? 'due_soon' : null;
}

/** The "Review by" cell: the date, a badge when it's due, and a click to change it. */
export function ReviewDateCell({ doc, onEdit }: { doc: CompanyDocument; onEdit: () => void }) {
  const stage = reviewStage(doc);
  const archived = doc.status !== 'ready';
  return (
    <button
      type="button"
      onClick={onEdit}
      className={cn(
        '-mx-2 flex flex-col items-start gap-1 rounded-md px-2 py-1 text-start transition-colors hover:bg-ink/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40',
        archived && 'text-ink-3',
      )}
      aria-label={t('Change the review date of {file}', { file: doc.filename })}
    >
      <span className="whitespace-nowrap text-[13.5px] underline decoration-ink-3/40 decoration-dotted underline-offset-4">
        {doc.review_by ? formatDate(doc.review_by) : t('No review date')}
      </span>
      {stage === 'overdue' && <Badge tone="danger">{t('Review due')}</Badge>}
      {stage === 'due_soon' && <Badge tone="warn">{t('Due soon')}</Badge>}
    </button>
  );
}

const QUICK: { months: number | null; label: string }[] = [
  { months: 6, label: /* i18n */ 'In 6 months' },
  { months: 12, label: /* i18n */ 'In 1 year' },
  { months: 24, label: /* i18n */ 'In 2 years' },
  { months: null, label: /* i18n */ 'No review date' },
];

/** Change a document's next review date, or record that it was reviewed today (next one in a year). */
export function DocumentReviewDialog({ doc, onClose }: { doc: CompanyDocument | null; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [date, setDate] = useState('');
  const [busy, setBusy] = useState<'save' | 'reviewed' | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!doc) return;
    setDate(doc.review_by ?? '');
    setError(null);
  }, [doc]);

  if (!doc) return null;

  const max = monthsFromToday(12 * MAX_YEARS_AHEAD);
  const changed = (date || null) !== doc.review_by;

  function apply(review: DocumentReview) {
    qc.setQueryData<CompanyDocument[]>(qk.documents, (docs) => docs?.map((d) => (d.document_id === review.document_id ? { ...d, ...review } : d)));
    void qc.invalidateQueries({ queryKey: qk.documents });
  }

  async function save() {
    if (date && date > max) return setError(t('Choose a review date within {n} years.', { n: MAX_YEARS_AHEAD }));
    setBusy('save');
    setError(null);
    try {
      apply(await documentsApi.setReviewDate(doc!.document_id, date || null));
      toast.success(date ? t('Review date set to {date}', { date: formatDate(date) }) : t('Review date removed'), doc!.filename);
      onClose();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function markReviewed() {
    setBusy('reviewed');
    setError(null);
    try {
      const review = await documentsApi.markReviewed(doc!.document_id, 12);
      apply(review);
      toast.success('Marked as reviewed', t('Next review: {date}', { date: formatDate(review.review_by) }));
      onClose();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      busy={!!busy}
      title={t('Review date')}
      description={tNodes('When {file} should next be checked to make sure it’s still accurate.', { file: <strong className="font-medium text-ink">{doc.filename}</strong> })}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={!!busy} className="me-auto">
            {t('Cancel')}
          </Button>
          {doc.status === 'ready' && (
            <Button variant="secondary" icon={<CalendarCheck2 className="h-4 w-4" />} onClick={markReviewed} loading={busy === 'reviewed'} disabled={!!busy}>
              {t('Mark as reviewed')}
            </Button>
          )}
          <Button onClick={save} loading={busy === 'save'} disabled={!!busy || !changed}>
            {t('Save date')}
          </Button>
        </>
      }
    >
      <div className="space-y-4 pb-3">
        <Field label={t('Next review')} error={error} hint={t('Admins get an email {n} days before this date and again when it’s reached.', { n: DUE_SOON_DAYS })}>
          {(p) => <Input {...p} type="date" value={date} max={max} onChange={(e) => setDate(e.target.value)} className="max-w-[220px]" />}
        </Field>
        <div className="flex flex-wrap gap-2" role="group" aria-label={t('Quick choices')}>
          {QUICK.map((q) => {
            const value = q.months === null ? '' : monthsFromToday(q.months);
            return (
              <Button key={q.label} variant={date === value ? 'primary' : 'secondary'} size="sm" onClick={() => setDate(value)} aria-pressed={date === value}>
                {t(q.label)}
              </Button>
            );
          })}
        </div>
        {doc.status !== 'ready' && <p className="text-[13px] text-ink-3">{t('Archived documents don’t get reminders.')}</p>}
        <p className="flex items-center gap-2 border-t border-line pt-3 text-[13px] text-ink-3">
          <CalendarClock className="h-4 w-4 shrink-0" aria-hidden />
          {doc.reviewed_at
            ? doc.reviewed_by
              ? t('Last reviewed {date} by {name}.', { date: formatDate(doc.reviewed_at), name: doc.reviewed_by })
              : t('Last reviewed {date}.', { date: formatDate(doc.reviewed_at) })
            : t('Not marked as reviewed yet.')}
        </p>
      </div>
    </Dialog>
  );
}
