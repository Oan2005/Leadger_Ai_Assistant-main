import { t } from '@/lib/i18n';
import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { ShieldAlert } from 'lucide-react';
import { slackApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import type { SlackStatus } from '@/lib/api/types';
import { qk } from '@/lib/queries';
import { ButtonLink } from '@/components/ui/Button';
import { Spinner } from '@/components/ui/Spinner';
import { useToast } from '@/components/ui/Toast';

// A code works once. React runs effects twice in development, so each code is only sent once per page load.
const sent = new Map<string, Promise<SlackStatus>>();

/** Where Slack sends the admin back to (APP_BASE_URL/settings/slack): finishes connecting the workspace. */
export default function SlackCallback() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const toast = useToast();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const code = params.get('code');
    const state = params.get('state');
    if (!code || !state) {
      setError(params.get('error') === 'access_denied' ? t('The connection was cancelled in Slack.') : t('This link is incomplete. Please try again.'));
      return;
    }
    let run = sent.get(code);
    if (!run) {
      run = slackApi.complete(code, state);
      sent.set(code, run);
    }
    let active = true;
    run.then(
      (status) => {
        if (!active) return;
        qc.setQueryData<SlackStatus>(qk.slack, status);
        toast.success('Slack connected', status.connection?.team_name);
        navigate('/settings/company', { replace: true });
      },
      (err) => active && setError(errorMessage(err)),
    );
    return () => {
      active = false;
    };
  }, [params, navigate, qc, toast]);

  return (
    <div className="mx-auto max-w-md py-20 text-center">
      {error ? (
        <>
          <div className="mx-auto mb-5 flex h-12 w-12 items-center justify-center rounded-full bg-danger-soft text-danger">
            <ShieldAlert className="h-6 w-6" aria-hidden />
          </div>
          <h1 className="text-[28px] text-ink">{t('Slack isn’t connected')}</h1>
          <p className="mt-3 text-[14.5px] text-ink-2" role="alert">
            {error}
          </p>
          <ButtonLink to="/settings/company" variant="secondary" className="mt-8">
            {t('Back to company settings')}
          </ButtonLink>
        </>
      ) : (
        <div className="flex flex-col items-center gap-4 text-ink-3">
          <Spinner className="h-6 w-6 text-primary" />
          <p className="eyebrow">{t('Connecting Slack…')}</p>
        </div>
      )}
    </div>
  );
}
