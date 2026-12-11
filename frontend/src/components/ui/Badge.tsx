import type { ReactNode } from 'react';
import { cn } from '@/lib/cn';

export type Tone = 'neutral' | 'primary' | 'accent' | 'violet' | 'warn' | 'danger';

const tones: Record<Tone, string> = {
  neutral: 'bg-ink/[0.06] text-ink-2',
  primary: 'bg-primary-soft text-primary',
  accent: 'bg-accent-soft text-accent',
  violet: 'bg-violet-soft text-violet',
  warn: 'bg-warn-soft text-warn',
  danger: 'bg-danger-soft text-danger',
};

const dots: Record<Tone, string> = {
  neutral: 'bg-ink-3',
  primary: 'bg-primary',
  accent: 'bg-accent',
  violet: 'bg-violet',
  warn: 'bg-warn',
  danger: 'bg-danger',
};

export function Badge({ tone = 'neutral', dot, children, className }: { tone?: Tone; dot?: boolean; children: ReactNode; className?: string }) {
  return (
    <span className={cn('inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[12px] font-medium', tones[tone], className)}>
      {dot && <span className={cn('h-1.5 w-1.5 rounded-full', dots[tone])} aria-hidden />}
      {children}
    </span>
  );
}
