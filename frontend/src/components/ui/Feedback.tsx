import { t } from '@/lib/i18n';
import type { ReactNode } from 'react';
import { AlertTriangle, Info, RotateCw, XCircle, CheckCircle2, type LucideIcon } from 'lucide-react';
import { cn } from '@/lib/cn';
import { Button } from './Button';

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn('animate-pulse rounded-md bg-ink/[0.07]', className)} aria-hidden />;
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  className,
}: {
  icon: LucideIcon;
  title: string;
  description?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('flex flex-col items-center px-6 py-12 text-center', className)}>
      <div className="mb-4 flex h-11 w-11 items-center justify-center rounded-xl border border-line bg-sunken text-ink-3">
        <Icon className="h-5 w-5" aria-hidden />
      </div>
      <p className="font-medium text-ink">{title}</p>
      {description && <p className="mt-1 max-w-sm text-[13.5px] text-ink-3">{description}</p>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

type AlertTone = 'info' | 'warn' | 'error' | 'success';
const alertStyles: Record<AlertTone, { box: string; icon: LucideIcon }> = {
  info: { box: 'border-primary/15 bg-primary-soft/60 text-ink', icon: Info },
  warn: { box: 'border-warn/20 bg-warn-soft text-ink', icon: AlertTriangle },
  error: { box: 'border-danger/20 bg-danger-soft text-ink', icon: XCircle },
  success: { box: 'border-accent/20 bg-accent-soft text-ink', icon: CheckCircle2 },
};
const iconTone: Record<AlertTone, string> = { info: 'text-primary', warn: 'text-warn', error: 'text-danger', success: 'text-accent' };

export function Alert({
  tone = 'info',
  title,
  children,
  action,
  className,
}: {
  tone?: AlertTone;
  title?: string;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  const { box, icon: Icon } = alertStyles[tone];
  return (
    <div className={cn('flex gap-3 rounded-lg border px-4 py-3 text-[13.5px]', box, className)} role={tone === 'error' ? 'alert' : 'status'}>
      <Icon className={cn('mt-0.5 h-4 w-4 shrink-0', iconTone[tone])} aria-hidden />
      <div className="min-w-0 flex-1">
        {title && <p className="font-medium">{title}</p>}
        {children && <div className={cn('text-ink-2', title && 'mt-0.5')}>{children}</div>}
      </div>
      {action && <div className="shrink-0 self-center">{action}</div>}
    </div>
  );
}

export function ErrorState({ message, onRetry, className }: { message: string; onRetry?: () => void; className?: string }) {
  return (
    <div className={cn('flex flex-col items-center px-6 py-10 text-center', className)} role="alert">
      <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-danger-soft text-danger">
        <XCircle className="h-5 w-5" aria-hidden />
      </div>
      <p className="font-medium text-ink">{t('Couldn’t load this')}</p>
      <p className="mt-1 max-w-md text-[13.5px] text-ink-3">{message}</p>
      {onRetry && (
        <Button variant="secondary" size="sm" className="mt-4" icon={<RotateCw className="h-3.5 w-3.5" />} onClick={onRetry}>
          {t('Try again')}
        </Button>
      )}
    </div>
  );
}
