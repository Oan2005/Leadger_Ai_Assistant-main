import { t } from '@/lib/i18n';
import { Lock } from 'lucide-react';
import { useAuth } from '@/lib/auth/AuthProvider';
import { Card } from '@/components/ui/Card';
import { ButtonLink } from '@/components/ui/Button';
import { cn } from '@/lib/cn';

/** Shown in place of a feature the company's plan doesn't include. `compact` suits a settings card. */
export function UpgradeNotice({ title, description, className, compact }: { title: string; description: string; className?: string; compact?: boolean }) {
  const { role } = useAuth();
  return (
    <Card className={className}>
      <div className={cn('mx-auto flex max-w-md flex-col items-center px-6 text-center', compact ? 'py-8' : 'py-14')}>
        <span className="flex h-11 w-11 items-center justify-center rounded-full bg-primary-soft text-primary">
          <Lock className="h-5 w-5" aria-hidden />
        </span>
        <h2 className="mt-4 font-sans text-[16px] font-semibold text-ink">{title}</h2>
        <p className="mt-1.5 text-[13.5px] text-ink-3">{description}</p>
        {role === 'admin' ? (
          <ButtonLink to="/settings/plan" variant="secondary" className="mt-5">
            {t('See plans')}
          </ButtonLink>
        ) : (
          <p className="mt-4 text-[13px] text-ink-2">{t('Ask your administrator about upgrading.')}</p>
        )}
      </div>
    </Card>
  );
}
