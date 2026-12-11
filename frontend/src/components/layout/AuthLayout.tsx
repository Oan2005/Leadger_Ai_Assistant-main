import { t } from '@/lib/i18n';
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Logo } from './Logo';
import { LanguageSwitcher } from '@/components/LanguageSwitcher';

function Specimen() {
  return (
    <figure className="rounded-xl border border-white/10 bg-white/[0.04] p-5" aria-label={t('Example of an employee question and answer')}>
      <div className="flex items-center justify-between font-mono text-2xs uppercase tracking-[0.12em] text-primary-fg/50">
        <span>{t('Example')}</span>
        <span>{t('Leave policy')}</span>
      </div>
      <div className="my-4 h-px bg-[linear-gradient(to_right,rgb(255_255_255/0.18)_50%,transparent_0)] bg-[length:8px_1px]" />
      <blockquote className="font-serif text-[17px] italic leading-snug text-primary-fg">
        {t('“How many annual leave days am I entitled to?”')}
      </blockquote>
      <div className="mt-4 border-s-2 border-accent ps-4 text-[13.5px] leading-relaxed text-primary-fg/75">
        {t('The answer comes from the policies your company uploaded — never from guesswork.')}
      </div>
    </figure>
  );
}

export function AuthLayout({ children, aside }: { children: ReactNode; aside?: ReactNode }) {
  return (
    <div className="grid min-h-screen bg-canvas lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)]">
      <aside className="relative hidden overflow-hidden bg-primary px-12 py-10 text-primary-fg lg:flex lg:flex-col">
        <div
          className="pointer-events-none absolute inset-0 opacity-[0.045]"
          style={{ backgroundImage: 'repeating-linear-gradient(to bottom, transparent 0 31px, rgb(255 255 255) 31px 32px)' }}
          aria-hidden
        />
        <Link to="/sign-in" className="relative w-fit">
          <Logo inverted />
        </Link>
        <div className="relative my-auto max-w-md py-12">
          {aside ?? (
            <>
              <p className="font-mono text-2xs uppercase tracking-[0.14em] text-primary-fg/55">{t('HR knowledge assistant')}</p>
              <h2 className="mt-4 text-[44px] leading-[1.05] text-primary-fg">
                {t('Every policy.')}
                <br />
                {t('One answer')} <em className="text-[#9FD3C7]">{t('away.')}</em>
              </h2>
              <p className="mt-5 text-[15.5px] leading-relaxed text-primary-fg/70">
                {t('Leadger turns your handbooks, leave policies and benefit guides into an assistant your employees can simply ask.')}
              </p>
              <div className="mt-10">
                <Specimen />
              </div>
            </>
          )}
        </div>
        <p className="relative font-mono text-2xs uppercase tracking-[0.12em] text-primary-fg/40">{t('One isolated knowledge base per company')}</p>
      </aside>

      <div className="flex flex-col px-4 py-8 sm:px-10">
        <div className="flex items-center justify-between lg:justify-end">
          <span className="lg:hidden">
            <Logo />
          </span>
          <LanguageSwitcher />
        </div>
        <div className="mx-auto flex w-full max-w-[420px] flex-1 flex-col justify-center py-10">{children}</div>
      </div>
    </div>
  );
}

export function AuthHeading({ eyebrow, title, description }: { eyebrow?: string; title: string; description?: ReactNode }) {
  return (
    <div className="mb-8">
      {eyebrow && <p className="eyebrow mb-3">{eyebrow}</p>}
      <h1 className="text-[30px] leading-tight text-ink">{title}</h1>
      {description && <p className="mt-2 text-[14.5px] text-ink-2">{description}</p>}
    </div>
  );
}
