import { Fragment, type ReactNode } from 'react';
import { Languages } from 'lucide-react';
import { cn } from '@/lib/cn';
import { LANGUAGES, useI18n } from '@/lib/i18n';

/** Switches between English and Arabic; shows the name of the language it switches to. */
export function LanguageSwitcher({ className }: { className?: string }) {
  const { lang, setLang, t } = useI18n();
  const next = LANGUAGES.find((l) => l.code !== lang)!;
  return (
    <button
      type="button"
      onClick={() => setLang(next.code)}
      lang={next.code}
      className={cn(
        'inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[13px] font-medium text-ink-2 hover:bg-ink/5 hover:text-ink',
        className,
      )}
      aria-label={t('Switch to {language}', { language: next.label })}
    >
      <Languages className="h-4 w-4" aria-hidden />
      {next.label}
    </button>
  );
}

/** Re-renders the whole app in the new language. Sign-in, cached data and the open conversation
 * survive: they live outside (AuthProvider, React Query, sessionStorage). */
export function LanguageRoot({ children }: { children: ReactNode }) {
  const { lang } = useI18n();
  return <Fragment key={lang}>{children}</Fragment>;
}
