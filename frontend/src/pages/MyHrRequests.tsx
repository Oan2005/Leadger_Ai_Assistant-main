import { t } from '@/lib/i18n';
import { LifeBuoy } from 'lucide-react';
import { useMyHrRequests } from '@/lib/queries';
import { errorMessage } from '@/lib/api/client';
import type { HrRequest, HrRequestStatus } from '@/lib/api/types';
import { formatRelative } from '@/lib/format';
import { PageHeader } from '@/components/layout/PageHeader';
import { Card } from '@/components/ui/Card';
import { Badge, type Tone } from '@/components/ui/Badge';
import { ButtonLink } from '@/components/ui/Button';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';

export const HR_STATUS: Record<HrRequestStatus, { label: string; tone: Tone }> = {
  open: { label: /* i18n */ 'Waiting for HR', tone: 'warn' },
  answered: { label: /* i18n */ 'Answered', tone: 'accent' },
  closed: { label: /* i18n */ 'Closed', tone: 'neutral' },
};

function RequestCard({ request }: { request: HrRequest }) {
  const status = HR_STATUS[request.status];
  return (
    <Card className="px-5 py-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Badge tone={status.tone} dot>
          {t(status.label)}
        </Badge>
        <span className="text-[12.5px] text-ink-3">{t('Sent {when}', { when: formatRelative(request.created_at) })}</span>
      </div>
      <p className="mt-3 whitespace-pre-wrap break-words text-[14.5px] text-ink" dir="auto">
        {request.question}
      </p>
      {request.status === 'answered' && request.hr_reply && (
        <div className="mt-3 rounded-lg border border-line bg-sunken px-4 py-3">
          <p className="eyebrow">{t('HR reply · {when}', { when: formatRelative(request.handled_at) })}</p>
          <p className="mt-1.5 whitespace-pre-wrap break-words text-[14.5px] text-ink" dir="auto">
            {request.hr_reply}
          </p>
        </div>
      )}
      {request.status === 'closed' && (
        <p className="mt-3 text-[13px] text-ink-3">{t('HR closed this request without a written reply {when}.', { when: formatRelative(request.handled_at) })}</p>
      )}
    </Card>
  );
}

export default function MyHrRequests() {
  const requests = useMyHrRequests();
  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader
        eyebrow={t('Account')}
        title={t('My HR requests')}
        description={t('Questions you sent to HR from the assistant, and HR’s replies.')}
      />
      {requests.isPending ? (
        <div className="space-y-3" aria-busy="true" aria-label={t('Loading requests')}>
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-28 w-full rounded-xl" />
          ))}
        </div>
      ) : requests.isError ? (
        <Card>
          <ErrorState message={errorMessage(requests.error)} onRetry={() => void requests.refetch()} />
        </Card>
      ) : requests.data.length === 0 ? (
        <Card>
          <EmptyState
            icon={LifeBuoy}
            title={t('No requests yet')}
            description={t('When the assistant can’t answer something, choose “Ask HR” under its answer to send the question to HR.')}
            action={
              <ButtonLink to="/assistant" variant="secondary" size="sm">
                {t('Open the assistant')}
              </ButtonLink>
            }
          />
        </Card>
      ) : (
        <div className="space-y-3">
          {requests.data.map((r) => (
            <RequestCard key={r.request_id} request={r} />
          ))}
        </div>
      )}
    </div>
  );
}
