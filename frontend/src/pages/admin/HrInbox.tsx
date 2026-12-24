import { t } from '@/lib/i18n';
import { useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { BadgeCheck, Inbox } from 'lucide-react';
import { qk, useHasFeature, useHrQueue } from '@/lib/queries';
import { hrRequestsApi } from '@/lib/api/services';
import { ApiError, errorMessage } from '@/lib/api/client';
import type { HrQueueItem, HrRequestStatus } from '@/lib/api/types';
import { formatRelative } from '@/lib/format';
import { cn } from '@/lib/cn';
import { PageHeader } from '@/components/layout/PageHeader';
import { ExportButton } from '@/components/ExportButton';
import { Card } from '@/components/ui/Card';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { useToast } from '@/components/ui/Toast';
import { HR_STATUS } from '@/pages/MyHrRequests';
import { ApprovedAnswerDialog, ApprovedAnswerLink, type ApprovedAnswerDraft } from '@/components/ApprovedAnswerDialog';

type Filter = 'all' | HrRequestStatus;
const FILTERS: Filter[] = ['open', 'answered', 'closed', 'all'];
const FILTER_LABEL: Record<Filter, string> = { open: /* i18n */ 'Open', answered: /* i18n */ 'Answered', closed: /* i18n */ 'Closed', all: /* i18n */ 'All' };

function RequestItem({ item, onReuse }: { item: HrQueueItem; onReuse?: (draft: ApprovedAnswerDraft) => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [reply, setReply] = useState('');
  const [busy, setBusy] = useState<'reply' | 'close' | null>(null);
  const status = HR_STATUS[item.status];

  async function handle(action: 'reply' | 'close') {
    setBusy(action);
    try {
      if (action === 'reply') await hrRequestsApi.reply(item.request_id, reply.trim());
      else await hrRequestsApi.close(item.request_id);
      toast.success(action === 'reply' ? t('Reply sent') : t('Request closed'), t('{name} can see it under My HR requests.', { name: item.asker_name ?? item.asker_email }));
      setReply('');
    } catch (err) {
      toast.error(action === 'reply' ? t('Couldn’t send the reply') : t('Couldn’t close the request'), errorMessage(err));
      if (!(err instanceof ApiError && (err.status === 404 || err.status === 409))) return;
    } finally {
      setBusy(null);
    }
    void qc.invalidateQueries({ queryKey: qk.hrQueue });
  }

  return (
    <Card className="px-5 py-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate font-medium text-ink">{item.asker_name || item.asker_email}</p>
          <p className="truncate text-[12.5px] text-ink-3">
            {item.asker_email} · {formatRelative(item.created_at)}
          </p>
        </div>
        <Badge tone={status.tone} dot>
          {item.status === 'open' ? t('Open') : t(status.label)}
        </Badge>
      </div>

      <p className="mt-3 whitespace-pre-wrap break-words text-[14.5px] text-ink" dir="auto">
        {item.question}
      </p>

      {item.assistant_answer && (
        <details className="mt-3 rounded-lg border border-line px-4 py-2.5">
          <summary className="cursor-pointer text-[13px] font-medium text-ink-2">{t('What the assistant answered')}</summary>
          <p className="mt-2 whitespace-pre-wrap break-words text-[13.5px] text-ink-2" dir="auto">
            {item.assistant_answer}
          </p>
        </details>
      )}

      {item.status === 'open' ? (
        <div className="mt-3">
          <label htmlFor={`reply-${item.request_id}`} className="sr-only">
            {t('Reply to {name}', { name: item.asker_name || item.asker_email })}
          </label>
          <textarea
            id={`reply-${item.request_id}`}
            value={reply}
            onChange={(e) => setReply(e.target.value)}
            maxLength={8000}
            rows={3}
            dir="auto"
            placeholder={t('Write a reply the employee will see…')}
            className="block w-full resize-y rounded-lg border border-line-strong bg-surface px-3 py-2 text-[14.5px] text-ink placeholder:text-ink-3 focus:border-primary focus:outline-none focus:ring-[3px] focus:ring-primary/15"
          />
          <div className="mt-2.5 flex flex-wrap gap-2">
            <Button size="sm" onClick={() => void handle('reply')} loading={busy === 'reply'} disabled={!reply.trim() || busy !== null}>
              {t('Send reply')}
            </Button>
            <Button size="sm" variant="secondary" onClick={() => void handle('close')} loading={busy === 'close'} disabled={busy !== null}>
              {t('Close without reply')}
            </Button>
          </div>
        </div>
      ) : (
        <div className="mt-3 rounded-lg border border-line bg-sunken px-4 py-3">
          <p className="eyebrow">
            {(() => {
              const vars = { name: item.handled_by_name, when: formatRelative(item.handled_at) };
              if (item.status === 'answered') return item.handled_by_name ? t('Reply by {name} · {when}', vars) : t('Reply · {when}', vars);
              return item.handled_by_name ? t('Closed by {name} · {when}', vars) : t('Closed · {when}', vars);
            })()}
          </p>
          {item.hr_reply && (
            <p className="mt-1.5 whitespace-pre-wrap break-words text-[14px] text-ink" dir="auto">
              {item.hr_reply}
            </p>
          )}
          {item.status === 'answered' && item.hr_reply && (item.approved_answer_id || onReuse) && (
            <div className="mt-2.5">
              {item.approved_answer_id ? (
                <ApprovedAnswerLink answerId={item.approved_answer_id} />
              ) : (
                <button
                  type="button"
                  onClick={() =>
                    onReuse?.({ questions: [item.question], answer: item.hr_reply ?? '', source_request_id: item.request_id })
                  }
                  className="inline-flex items-center gap-1 text-[12.5px] font-medium text-primary underline-offset-4 hover:underline"
                >
                  <BadgeCheck className="h-3.5 w-3.5" aria-hidden />
                  {t('Reuse as approved answer')}
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

export default function HrInbox() {
  const queue = useHrQueue();
  const canApprove = useHasFeature('approved_answers') === true;
  const [draft, setDraft] = useState<ApprovedAnswerDraft | null>(null);
  const [filter, setFilter] = useState<Filter>('open');

  const items = useMemo(() => queue.data?.requests ?? [], [queue.data]);
  const counts = useMemo(() => {
    const c: Record<Filter, number> = { all: items.length, open: 0, answered: 0, closed: 0 };
    items.forEach((r) => c[r.status]++);
    return c;
  }, [items]);
  const shown = items.filter((r) => filter === 'all' || r.status === filter);

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        eyebrow={t('Workspace')}
        title={t('HR inbox')}
        description={t('Questions employees sent to HR from the assistant, usually because your documents don’t cover them. Replies appear on the employee’s My HR requests page.')}
        actions={<ExportButton kind="hr-requests" />}
      />

      <div role="group" aria-label={t('Filter by status')} className="mb-4 inline-flex gap-0.5 rounded-lg border border-line bg-sunken p-0.5">
        {FILTERS.map((f) => {
          const active = filter === f;
          return (
            <button
              key={f}
              type="button"
              aria-pressed={active}
              onClick={() => setFilter(f)}
              className={cn(
                'inline-flex h-8 items-center gap-2 rounded-md px-3 text-[13px] font-medium transition-colors',
                active ? 'bg-surface text-ink shadow-card' : 'text-ink-3 hover:text-ink',
              )}
            >
              {t(FILTER_LABEL[f])}
              {queue.isSuccess && <span className={cn('tabular text-[12px]', active ? 'text-ink-2' : 'text-ink-3')}>{counts[f]}</span>}
            </button>
          );
        })}
      </div>

      {queue.isPending ? (
        <div className="space-y-3" aria-busy="true" aria-label={t('Loading requests')}>
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-36 w-full rounded-xl" />
          ))}
        </div>
      ) : queue.isError ? (
        <Card>
          <ErrorState message={errorMessage(queue.error)} onRetry={() => void queue.refetch()} />
        </Card>
      ) : shown.length === 0 ? (
        <Card>
          <EmptyState
            icon={Inbox}
            title={filter === 'open' ? t('No open requests') : filter === 'answered' ? t('No answered requests') : filter === 'closed' ? t('No closed requests') : t('No requests yet')}
            description={
              filter === 'open'
                ? t('When an employee sends a question to HR from the assistant, it appears here.')
                : t('Requests with this status will appear here.')
            }
          />
        </Card>
      ) : (
        <div className="space-y-3">
          {shown.map((item) => (
            <RequestItem key={item.request_id} item={item} onReuse={canApprove ? setDraft : undefined} />
          ))}
        </div>
      )}
      <ApprovedAnswerDialog open={draft !== null} onOpenChange={(o) => !o && setDraft(null)} draft={draft} />
    </div>
  );
}
