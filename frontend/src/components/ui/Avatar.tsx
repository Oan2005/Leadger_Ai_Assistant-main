import { cn } from '@/lib/cn';
import { initials } from '@/lib/format';

const palette = ['bg-primary-soft text-primary', 'bg-accent-soft text-accent', 'bg-violet-soft text-violet', 'bg-warn-soft text-warn'];

function hash(s: string) {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return Math.abs(h);
}

export function Avatar({ name, seed, size = 'md', className }: { name: string; seed?: string; size?: 'sm' | 'md' | 'lg'; className?: string }) {
  const dims = size === 'sm' ? 'h-7 w-7 text-[11px]' : size === 'lg' ? 'h-14 w-14 text-lg' : 'h-9 w-9 text-[13px]';
  return (
    <span
      className={cn('inline-flex shrink-0 items-center justify-center rounded-full font-semibold', dims, palette[hash(seed ?? name) % palette.length], className)}
      aria-hidden
    >
      {initials(name)}
    </span>
  );
}
