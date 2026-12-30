import { t } from '@/lib/i18n';
import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { CircleCheck, Info } from 'lucide-react';
import { slackApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import type { SlackStatus } from '@/lib/api/types';
import { formatDate } from '@/lib/format';
import { qk, useSlack } from '@/lib/queries';
import { UpgradeNotice } from '@/components/UpgradeNotice';
import { Card, CardHeader } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { ConfirmDialog } from '@/components/ui/Dialog';
import { ErrorState, Skeleton } from '@/components/ui/Feedback';
import { useToast } from '@/components/ui/Toast';

/** Company settings: asking the assistant from Slack (admins, Max plan, app/chat_apps/slack.py). */
export function SlackCard({ className }: { className?: string }) {
  const qc = useQueryClient();
  const toast = useToast();
  const slack = useSlack();
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);

  const header = <CardHeader title={t('Slack')} description={t('Let your team ask the assistant in a private Slack message.')} />;

  if (slack.isPending) {
    return (
      <Card className={className}>
        {header}
        <div className="p-5">
          <Skeleton className="h-16" />
        </div>
      </Card>
    );
  }
  if (slack.isError) {
    return (
      <Card className={className}>
        {header}
        <ErrorState message={errorMessage(slack.error)} onRetry={() => slack.refetch()} />
      </Card>
    );
  }

  const { available, plan_allows, connection } = slack.data;

  // Nothing to disconnect, and nothing the plan lets them connect.
  if (!plan_allows && !connection) {
    return (
      <UpgradeNotice
        compact
        className={className}
        title={t('Asking from Slack is part of the Max plan')}
        description={t('Your team asks in a private Slack message and gets the same answers, from the documents each person may see.')}
      />
    );
  }

  async function connect() {
    setBusy(true);
    try {
      window.location.assign((await slackApi.connect()).url);
    } catch (err) {
      toast.error('Couldn’t connect Slack', errorMessage(err));
      setBusy(false);
    }
  }

  async function disconnect() {
    setBusy(true);
    try {
      qc.setQueryData<SlackStatus>(qk.slack, await slackApi.disconnect());
      setConfirming(false);
      toast.success('Slack disconnected');
    } catch (err) {
      toast.error('Couldn’t disconnect Slack', errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const note = !plan_allows
    ? t('Your plan no longer includes this, so the assistant doesn’t answer in Slack. You can still disconnect it.')
    : !available
      ? t('Slack isn’t set up on this Leadger server yet. Ask whoever runs it to turn it on.')
      : null;

  return (
    <Card className={className}>
      {header}
      <div className="space-y-4 px-5 pb-5 pt-4">
        {note && (
          <p className="flex items-start gap-2 rounded-lg bg-sunken px-3 py-2.5 text-[13px] text-ink-2">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-ink-3" aria-hidden />
            {note}
          </p>
        )}
        {connection ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex min-w-0 items-start gap-2.5">
                <CircleCheck className="mt-0.5 h-4 w-4 shrink-0 text-accent" aria-hidden />
                <div className="min-w-0">
                  <p className="break-words text-[14px] font-medium text-ink">
                    <bdi>{connection.team_name}</bdi>
                  </p>
                  <p className="text-[12.5px] text-ink-3">{t('Connected {date}', { date: formatDate(connection.connected_at) })}</p>
                </div>
              </div>
              <Button variant="secondary" size="sm" disabled={busy} onClick={() => setConfirming(true)}>
                {t('Disconnect')}
              </Button>
            </div>
            {plan_allows && available && (
              <p className="text-[13px] text-ink-2">
                {t('In Slack, open Apps, choose Leadger and send it a question. It answers people whose Slack email is the same as their Leadger email.')}
              </p>
            )}
          </>
        ) : (
          <>
            <p className="text-[13px] text-ink-2">
              {t('Your team gets the same answers as here, from the documents each person may see. Leadger only answers in private messages, never in channels.')}
            </p>
            {available && (
              <div className="flex justify-end">
                <Button loading={busy} onClick={() => void connect()}>
                  {t('Connect Slack')}
                </Button>
              </div>
            )}
          </>
        )}
      </div>
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        busy={busy}
        title={t('Disconnect Slack?')}
        description={t('The assistant stops answering in Slack and the Leadger app is removed from it. Questions already asked stay in Leadger.')}
        confirmLabel={t('Disconnect')}
        onConfirm={() => void disconnect()}
      />
    </Card>
  );
}
