import { t } from '@/lib/i18n';
import { cn } from '@/lib/cn';

export function LogoMark({ className, inverted }: { className?: string; inverted?: boolean }) {
  return (
    <svg viewBox="0 0 32 32" className={cn('h-7 w-7 shrink-0', className)} aria-hidden>
      <rect width="32" height="32" rx="7" className={inverted ? 'fill-primary-fg' : 'fill-primary'} />
      <rect x="8" y="8" width="16" height="16" rx="1.5" fill="none" strokeWidth="1.8" className={inverted ? 'stroke-primary' : 'stroke-primary-fg'} />
      <path d="M12 13h8M12 16.5h8M12 20h5" strokeWidth="1.8" strokeLinecap="round" className={inverted ? 'stroke-primary' : 'stroke-primary-fg'} />
    </svg>
  );
}

export function Logo({ className, inverted }: { className?: string; inverted?: boolean }) {
  return (
    <span className={cn('inline-flex items-center gap-2.5', className)}>
      <LogoMark inverted={inverted} />
      <span className={cn('font-serif text-[19px] font-semibold tracking-[-0.01em]', inverted ? 'text-primary-fg' : 'text-ink')}>{t('Leadger')}</span>
    </span>
  );
}
