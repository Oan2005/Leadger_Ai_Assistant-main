import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';
import { cn } from '@/lib/cn';
import { Skeleton } from '@/components/ui/Feedback';

export function StatTile({
  label,
  value,
  hint,
  icon: Icon,
  loading,
  className,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  icon?: LucideIcon;
  loading?: boolean;
  className?: string;
}) {
  return (
    <div className={cn('card flex flex-col p-5', className)}>
      <div className="flex items-center justify-between gap-2">
        <p className="text-[13px] text-ink-3">{label}</p>
        {Icon && <Icon className="h-4 w-4 text-ink-3" aria-hidden />}
      </div>
      {loading ? (
        <>
          <Skeleton className="mt-3 h-8 w-24" />
          <Skeleton className="mt-2 h-3.5 w-32" />
        </>
      ) : (
        <>
          <p className="mt-2 text-[28px] font-semibold leading-tight tracking-[-0.01em] text-ink">{value}</p>
          {hint && <p className="mt-1 text-[12.5px] text-ink-3">{hint}</p>}
        </>
      )}
    </div>
  );
}
