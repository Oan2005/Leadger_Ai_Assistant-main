import { t } from '@/lib/i18n';
import type { HTMLAttributes, ReactNode, TdHTMLAttributes, ThHTMLAttributes } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { cn } from '@/lib/cn';
import { Button } from './Button';

export function Table({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <div className={cn('overflow-x-auto', className)}>
      <table className="w-full border-collapse text-start text-[14px]">{children}</table>
    </div>
  );
}

export const THead = ({ children }: { children: ReactNode }) => (
  <thead className="border-y border-line bg-sunken/80">{children}</thead>
);

export const Th = ({ className, ...rest }: ThHTMLAttributes<HTMLTableCellElement>) => (
  <th scope="col" className={cn('whitespace-nowrap px-5 py-2.5 text-start font-mono text-2xs font-medium uppercase tracking-[0.1em] text-ink-3', className)} {...rest} />
);

export const Tr = ({ className, ...rest }: HTMLAttributes<HTMLTableRowElement>) => (
  <tr className={cn('border-b border-line last:border-b-0 transition-colors hover:bg-sunken/60', className)} {...rest} />
);

export const Td = ({ className, ...rest }: TdHTMLAttributes<HTMLTableCellElement>) => (
  <td className={cn('px-5 py-3 align-middle text-ink-2', className)} {...rest} />
);

export function Pagination({
  page,
  pageCount,
  total,
  pageSize,
  onPage,
  noun = 'items',
}: {
  page: number;
  pageCount: number;
  total: number;
  pageSize: number;
  onPage: (p: number) => void;
  noun?: string;
}) {
  if (total === 0) return null;
  const from = page * pageSize + 1;
  const to = Math.min(total, (page + 1) * pageSize);
  return (
    <nav className="flex items-center justify-between gap-3 border-t border-line px-5 py-3 text-[13px] text-ink-3" aria-label={t('Pagination')}>
      <span className="tabular">
        {t('{from}–{to} of {total} {noun}', { from, to, total, noun: noun ?? '' })}
      </span>
      {pageCount > 1 && (
        <div className="flex items-center gap-1">
          <Button variant="ghost" size="icon" className="h-8 w-8" onClick={() => onPage(page - 1)} disabled={page === 0} aria-label={t('Previous page')}>
            <ChevronLeft className="h-4 w-4 rtl:rotate-180" />
          </Button>
          <span className="tabular px-1">
            {page + 1} / {pageCount}
          </span>
          <Button variant="ghost" size="icon" className="h-8 w-8" onClick={() => onPage(page + 1)} disabled={page >= pageCount - 1} aria-label={t('Next page')}>
            <ChevronRight className="h-4 w-4 rtl:rotate-180" />
          </Button>
        </div>
      )}
    </nav>
  );
}
