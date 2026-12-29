import { t } from '@/lib/i18n';
import { useState } from 'react';
import { errorMessage } from '@/lib/api/client';
import type { SsoProvider } from '@/lib/api/types';
import { beginSsoSignIn } from '@/lib/auth/sso';
import { useSsoProviders } from '@/lib/queries';
import { Button } from '@/components/ui/Button';

function GoogleMark() {
  return (
    <svg viewBox="0 0 48 48" className="h-[18px] w-[18px]" aria-hidden>
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
      <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-7.9l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
    </svg>
  );
}

function MicrosoftMark() {
  return (
    <svg viewBox="0 0 21 21" className="h-[17px] w-[17px]" aria-hidden>
      <rect x="1" y="1" width="9" height="9" fill="#F25022" />
      <rect x="11" y="1" width="9" height="9" fill="#7FBA00" />
      <rect x="1" y="11" width="9" height="9" fill="#00A4EF" />
      <rect x="11" y="11" width="9" height="9" fill="#FFB900" />
    </svg>
  );
}

export const PROVIDER_MARKS: Record<string, () => JSX.Element> = { google: GoogleMark, azure: MicrosoftMark };

/**
 * "Continue with Google / Microsoft" (app/auth/sso.py), shown only for the providers this server has
 * turned on. `invite` words them for accepting an invitation. A divider follows unless `alone`.
 */
export function SsoButtons({
  next,
  invite,
  alone,
  onError,
}: {
  next?: string;
  invite?: boolean;
  alone?: boolean;
  onError: (message: string | null) => void;
}) {
  const providers = useSsoProviders();
  const [busy, setBusy] = useState<string | null>(null);
  if (!providers.data?.length) return null;

  async function go(provider: SsoProvider) {
    setBusy(provider.id);
    onError(null);
    try {
      await beginSsoSignIn(provider.id, next);
    } catch (err) {
      onError(errorMessage(err));
      setBusy(null);
    }
  }

  return (
    <div className="space-y-5">
      <div className="space-y-2.5">
        {providers.data.map((provider) => {
          const Mark = PROVIDER_MARKS[provider.id];
          return (
            <Button
              key={provider.id}
              variant="secondary"
              size="lg"
              className="w-full"
              loading={busy === provider.id}
              disabled={busy !== null && busy !== provider.id}
              icon={busy !== provider.id && Mark ? <Mark /> : undefined}
              onClick={() => void go(provider)}
            >
              {invite ? t('Accept with {provider}', { provider: provider.name }) : t('Continue with {provider}', { provider: provider.name })}
            </Button>
          );
        })}
      </div>
      {!alone && (
        <div className="flex items-center gap-3 text-2xs uppercase tracking-[0.12em] text-ink-3" role="separator">
          <span className="h-px flex-1 bg-line" aria-hidden />
          {t('or')}
          <span className="h-px flex-1 bg-line" aria-hidden />
        </div>
      )}
    </div>
  );
}
