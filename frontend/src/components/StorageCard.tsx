import { t } from '@/lib/i18n';
import { errorMessage } from '@/lib/api/client';
import { Database } from 'lucide-react';
import { cn } from '@/lib/cn';
import { useStorage } from '@/lib/queries';
import { formatNumber } from '@/lib/format';
import { Card, CardHeader } from '@/components/ui/Card';
import { ErrorState, Skeleton } from '@/components/ui/Feedback';

export function StorageCard({ className }: { className?: string }) {
  const { data, isPending, isError, error, refetch } = useStorage();

  return (
    <Card className={className}>
      <CardHeader eyebrow={t('Knowledge base')} title={t('Storage')} description={t('Indexed document passages used to answer questions.')} />
      <div className="px-5 pb-5 pt-4">
        {isPending ? (
          <div className="space-y-3">
            <Skeleton className="h-8 w-28" />
            <Skeleton className="h-2 w-full" />
            <Skeleton className="h-4 w-40" />
          </div>
        ) : isError ? (
          <ErrorState className="py-4" message={errorMessage(error)} onRetry={() => void refetch()} />
        ) : (
          <>
            <div className="flex items-baseline gap-2">
              <span className="font-serif text-[32px] leading-none text-ink tabular">{data.percent.toFixed(data.percent < 10 ? 1 : 0)}%</span>
              <span className="text-[13px] text-ink-3">{t('used')}</span>
            </div>
            <div
              className="mt-4 h-2 overflow-hidden rounded-full bg-ink/[0.07]"
              role="meter"
              aria-label={t('Knowledge base storage used')}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(data.percent)}
            >
              <div
                className={cn('h-full rounded-full transition-[width] duration-500', data.percent > 90 ? 'bg-danger' : data.percent > 75 ? 'bg-warn' : 'bg-accent')}
                style={{ width: `${Math.max(data.percent, data.used > 0 ? 1.5 : 0)}%` }}
              />
            </div>
            <dl className="mt-4 grid grid-cols-2 gap-3 text-[13px]">
              <div>
                <dt className="text-ink-3">{t('Chunks indexed')}</dt>
                <dd className="mt-0.5 font-medium text-ink tabular">{formatNumber(data.used)}</dd>
              </div>
              <div>
                <dt className="text-ink-3">{t('Remaining')}</dt>
                <dd className="mt-0.5 font-medium text-ink tabular">{data.remaining !== null ? formatNumber(data.remaining) : '—'}</dd>
              </div>
            </dl>
            {data.limit !== null && (
              <p className="mt-3 text-2xs text-ink-3">
                {t('Plan limit: {n} chunks. Uploads that would go over it are refused.', { n: formatNumber(data.limit) })}
              </p>
            )}
            {data.used === 0 && (
              <p className="mt-3 flex items-center gap-1.5 text-[12.5px] text-ink-3">
                <Database className="h-3.5 w-3.5" aria-hidden /> {t('Nothing indexed yet — upload your first document.')}
              </p>
            )}
          </>
        )}
      </div>
    </Card>
  );
}
