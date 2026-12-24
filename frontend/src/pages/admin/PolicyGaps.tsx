import { t, tn } from '@/lib/i18n';
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { CheckCheck, CircleCheck, FileQuestion, FileUp, RotateCcw } from 'lucide-react';
import { useAuth } from '@/lib/auth/AuthProvider';
import { ApiError, errorMessage } from '@/lib/api/client';
import { policyGapsApi } from '@/lib/api/services';
import type { HandledPolicyGap, PolicyGap } from '@/lib/api/types';
import { qk, useHasFeature, usePolicyGaps } from '@/lib/queries';
import { formatDate, formatNumber, formatRelative, humanize } from '@/lib/format';
import { PageHeader } from '@/components/layout/PageHeader';
import { ExportButton } from '@/components/ExportButton';
import { PeriodPicker, parsePeriod, periodParam, type Period } from '@/components/PeriodPicker';
import { UpgradeNotice } from '@/components/UpgradeNotice';
import { Card, CardHeader } from '@/components/ui/Card';
import { Badge } from '@/components/ui/Badge';
import { Button, ButtonLink } from '@/components/ui/Button';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { useToast } from '@/components/ui/Toast';

/** The analysis's catch-all topic reads better as "Other topics". */
export const topicLabel = (topic: string) => (topic === 'other' ? t('Other topics') : humanize(topic));

const isPlanRefusal = (err: unknown) =>
  err instanceof ApiError && (err.body as { detail?: { code?: string } } | undefined)?.detail?.code === 'plan_feature';

function GapCard({ gap, busy, onHandled }: { gap: PolicyGap; busy: boolean; onHandled: () => void }) {
  const { role } = useAuth();
  const topic = topicLabel(gap.topic);
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="font-sans text-[16px] font-semibold text-ink">{topic}</h2>
          <p className="mt-1 text-[13px] text-ink-3">
            {tn(gap.questions, '{n} unanswered question', '{n} unanswered questions')}
            {' · '}
            {tn(gap.people, '{n} person asking', '{n} people asking')}
            {' · '}
            {t('last asked {when}', { when: formatRelative(gap.last_asked) })}
          </p>
        </div>
        <Badge tone={gap.questions >= 5 ? 'warn' : 'neutral'}>{formatNumber(gap.questions)}</Badge>
      </div>

      <p className="mt-4 text-[14px] text-ink-2">
        {t('Employees asked about {topic} and your documents had no answer. Consider writing a policy for it, or adding it to an existing one.', { topic: topic.toLowerCase() })}
      </p>
      {gap.handled_at && (
        <p className="mt-2 text-[12.5px] text-ink-3">
          {gap.handled_by
            ? t('Marked as handled {when} by {name}, and asked about again since.', { when: formatRelative(gap.handled_at), name: gap.handled_by })
            : t('Marked as handled {when}, and asked about again since.', { when: formatRelative(gap.handled_at) })}
        </p>
      )}

      {gap.samples.length > 0 && (
        <div className="mt-4">
          <p className="eyebrow mb-2">{t('What employees asked')}</p>
          <ul className="space-y-2">
            {gap.samples.map((s) => (
              <li key={s.conversation_id} className="flex items-baseline justify-between gap-4 rounded-lg bg-sunken px-3 py-2 text-[13.5px]">
                <span className="min-w-0 text-ink" dir="auto">
                  {s.question}
                </span>
                <span className="shrink-0 text-2xs text-ink-3">{formatDate(s.asked_at)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="mt-4 flex flex-wrap gap-2">
        <Button variant="secondary" size="sm" loading={busy} icon={<CheckCheck className="h-3.5 w-3.5" />} onClick={onHandled}>
          {t('Mark as handled')}
        </Button>
        {role === 'admin' && (
          <ButtonLink to="/documents" variant="ghost" size="sm" icon={<FileUp className="h-3.5 w-3.5" />}>
            {t('Upload a document')}
          </ButtonLink>
        )}
      </div>
    </Card>
  );
}

function HandledList({ items, busyTopic, onReopen }: { items: HandledPolicyGap[]; busyTopic: string | null; onReopen: (topic: string) => void }) {
  return (
    <Card className="mt-6">
      <CardHeader
        eyebrow={t('Handled')}
        title={t('Marked as handled')}
        description={t('These come back on their own when someone asks about them again.')}
      />
      <ul className="mt-3 divide-y divide-line border-t border-line">
        {items.map((h) => (
          <li key={h.topic} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3">
            <div className="min-w-0">
              <p className="text-[14px] font-medium text-ink">{topicLabel(h.topic)}</p>
              <p className="text-[12.5px] text-ink-3">
                {tn(h.questions, '{n} question', '{n} questions')}
                {' · '}
                {h.handled_by
                  ? t('handled {when} by {name}', { when: formatRelative(h.handled_at), name: h.handled_by })
                  : t('handled {when}', { when: formatRelative(h.handled_at) })}
              </p>
            </div>
            <Button variant="ghost" size="sm" loading={busyTopic === h.topic} icon={<RotateCcw className="h-3.5 w-3.5" />} onClick={() => onReopen(h.topic)}>
              {t('Reopen')}
            </Button>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export default function PolicyGaps() {
  const [params, setParams] = useSearchParams();
  const days = parsePeriod(params.get('days'));
  const included = useHasFeature('policy_gaps');
  const gaps = usePolicyGaps(days, included !== false);
  const qc = useQueryClient();
  const toast = useToast();
  const [busyTopic, setBusyTopic] = useState<string | null>(null);

  const setDays = (d: Period) => setParams((p) => {
    p.set('days', periodParam(d));
    return p;
  }, { replace: true });

  async function act(topic: string, action: 'handle' | 'reopen') {
    setBusyTopic(topic);
    try {
      if (action === 'handle') {
        await policyGapsApi.markHandled(topic);
        toast.success(t('Marked as handled'), t('{topic} comes back if someone asks about it again.', { topic: topicLabel(topic) }));
      } else {
        await policyGapsApi.reopen(topic);
        toast.success(t('Reopened'), topicLabel(topic));
      }
      await qc.invalidateQueries({ queryKey: qk.policyGaps });
    } catch (err) {
      toast.error('Something went wrong.', errorMessage(err));
    } finally {
      setBusyTopic(null);
    }
  }

  const locked = included === false || isPlanRefusal(gaps.error);
  const data = gaps.data;
  const total = data?.gaps.reduce((n, g) => n + g.questions, 0) ?? 0;

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        eyebrow={t('Workspace')}
        title={t('Missing policies')}
        description={t('Questions employees asked that your documents couldn’t answer, grouped by topic. Each one points to a policy to write or update.')}
        actions={!locked && <ExportButton kind="policy-gaps" query={{ days }} />}
      />

      {locked ? (
        <UpgradeNotice
          title={t('Missing-policy suggestions are part of the Pro and Max plans')}
          description={t('See which topics employees keep asking about that your documents don’t cover, so you know which policy to write next.')}
        />
      ) : (
        <>
          <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
            <PeriodPicker value={days} onChange={setDays} />
            {data && data.gaps.length > 0 && (
              <p className="text-[13px] text-ink-3" aria-live="polite">
                {tn(data.gaps.length, '{n} topic', '{n} topics')} · {tn(total, '{n} unanswered question', '{n} unanswered questions')}
              </p>
            )}
          </div>

          {gaps.isPending ? (
            <div className="space-y-4">
              {[0, 1, 2].map((i) => (
                <Skeleton key={i} className="h-48 w-full" />
              ))}
            </div>
          ) : gaps.isError ? (
            <Card>
              <ErrorState className="py-10" message={errorMessage(gaps.error)} onRetry={() => void gaps.refetch()} />
            </Card>
          ) : gaps.data.gaps.length === 0 ? (
            <Card>
              <EmptyState
                icon={gaps.data.handled.length ? CircleCheck : FileQuestion}
                title={t('No missing policies found')}
                description={t('Every question in this period was answered from your documents, or its topic is marked as handled.')}
              />
            </Card>
          ) : (
            <div className="space-y-4">
              {gaps.data.gaps.map((gap) => (
                <GapCard key={gap.topic} gap={gap} busy={busyTopic === gap.topic} onHandled={() => void act(gap.topic, 'handle')} />
              ))}
            </div>
          )}

          {data && data.handled.length > 0 && <HandledList items={data.handled} busyTopic={busyTopic} onReopen={(topic) => void act(topic, 'reopen')} />}

          <p className="mt-6 text-[12.5px] text-ink-3">
            {t('Each question is checked automatically after it’s answered, so a few may be grouped under the wrong topic.')}
          </p>
        </>
      )}
    </div>
  );
}
