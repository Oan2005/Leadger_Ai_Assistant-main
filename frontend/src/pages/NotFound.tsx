import { t } from '@/lib/i18n';
import { ButtonLink } from '@/components/ui/Button';
import { Logo } from '@/components/layout/Logo';

export default function NotFound() {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-canvas px-4 text-center">
      <Logo />
      <p className="eyebrow mt-10">{t('Error 404')}</p>
      <h1 className="mt-3 text-[32px] text-ink">{t('This page isn’t in the ledger')}</h1>
      <p className="mt-2 max-w-sm text-[14.5px] text-ink-2">{t('The link may be broken, or the page may have moved.')}</p>
      <ButtonLink to="/" className="mt-8">
        {t('Back to Leadger')}
      </ButtonLink>
    </div>
  );
}
