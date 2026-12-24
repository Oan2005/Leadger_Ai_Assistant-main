import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Eye, Send } from 'lucide-react';
import { useI18n, LANGUAGES } from '@/lib/i18n';
import { notificationsApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import type { NotificationSettings } from '@/lib/api/types';
import { qk, useNotificationSettings } from '@/lib/queries';
import { formatDate } from '@/lib/format';
import { Card, CardHeader } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Dialog } from '@/components/ui/Dialog';
import { Switch } from '@/components/ui/Switch';
import { Skeleton, ErrorState } from '@/components/ui/Feedback';
import { useToast } from '@/components/ui/Toast';
import { UpgradeNotice } from '@/components/UpgradeNotice';

type Choice = 'weekly_report' | 'review_reminders';

/** Profile: which Leadger emails an admin or HR member gets. The email footer links here (#notifications). */
export function EmailNotificationsCard({ className }: { className?: string }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const toast = useToast();
  const settings = useNotificationSettings();
  const [saving, setSaving] = useState<Choice | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);

  async function toggle(choice: Choice, value: boolean) {
    const before = qc.getQueryData<NotificationSettings>(qk.notifications);
    if (before) qc.setQueryData<NotificationSettings>(qk.notifications, { ...before, [choice]: value });
    setSaving(choice);
    try {
      qc.setQueryData(qk.notifications, await notificationsApi.update({ [choice]: value }));
    } catch (err) {
      if (before) qc.setQueryData(qk.notifications, before);
      toast.error('Couldn’t save your email settings', errorMessage(err));
    } finally {
      setSaving(null);
    }
  }

  if (settings.isPending) {
    return (
      <Card id="notifications" className={className}>
        <CardHeader title={t('Email notifications')} />
        <div className="space-y-3 p-5">
          <Skeleton className="h-5 w-2/3" />
          <Skeleton className="h-5 w-1/2" />
        </div>
      </Card>
    );
  }

  if (settings.isError) {
    return (
      <Card id="notifications" className={className}>
        <CardHeader title={t('Email notifications')} />
        <ErrorState message={errorMessage(settings.error)} onRetry={() => settings.refetch()} />
      </Card>
    );
  }

  const s = settings.data;
  if (!s.available.weekly_report && !s.available.review_reminders) {
    return (
      <div id="notifications" className={className}>
        <UpgradeNotice
          compact
          title={t('Weekly HR report emails are part of the Pro and Max plans')}
          description={t('Get a summary of what your team asked, what went unanswered and which documents need a review, every week.')}
        />
      </div>
    );
  }

  const languageName = LANGUAGES.find((l) => l.code === s.language)?.label ?? s.language;

  return (
    <Card id="notifications" className={className}>
      <CardHeader
        title={t('Email notifications')}
        description={t('Emails are written in {language}, the language you use Leadger in.', { language: languageName })}
      />
      <div className="space-y-5 px-5 pb-5 pt-4">
        {s.available.weekly_report && (
          <Switch
            label={t('Weekly HR report')}
            description={t('Questions asked, what went unanswered, missing policies and open HR requests. Skipped in weeks with nothing to report.')}
            checked={s.weekly_report}
            busy={saving === 'weekly_report'}
            onChange={(v) => toggle('weekly_report', v)}
          />
        )}
        {s.available.review_reminders && (
          <Switch
            label={t('Document review reminders')}
            description={t('An email 30 days before a document’s review date, and another when it’s due.')}
            checked={s.review_reminders}
            busy={saving === 'review_reminders'}
            onChange={(v) => toggle('review_reminders', v)}
          />
        )}
        {s.available.weekly_report && (
          <div className="flex flex-wrap items-center gap-2 border-t border-line pt-4">
            <Button variant="secondary" size="sm" icon={<Eye className="h-3.5 w-3.5" />} onClick={() => setPreviewOpen(true)}>
              {t('Preview this week’s report')}
            </Button>
          </div>
        )}
      </div>
      {s.available.weekly_report && <WeeklyReportPreviewDialog open={previewOpen} onOpenChange={setPreviewOpen} />}
    </Card>
  );
}

/** This week's report as the caller would get it, rendered in a sandboxed frame, with a button to email it to themselves. */
function WeeklyReportPreviewDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const [sending, setSending] = useState(false);
  const preview = useQuery({
    queryKey: ['weekly-report-preview', lang],
    queryFn: () => notificationsApi.preview(lang),
    enabled: open,
    staleTime: 60_000,
    retry: 1,
  });

  async function sendTest() {
    setSending(true);
    try {
      const res = await notificationsApi.sendTest(lang);
      toast.success(t('Test email sent'), t('Check the inbox of {email}.', { email: res.sent_to }));
    } catch (err) {
      toast.error('Couldn’t send the test email', errorMessage(err));
    } finally {
      setSending(false);
    }
  }

  const range = preview.data
    ? t('{from} – {to}', { from: formatDate(preview.data.first_day), to: formatDate(preview.data.last_day) })
    : undefined;

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      size="lg"
      title={t('This week’s report')}
      description={range ? t('Covering {range}. The real one goes out on your company’s report day.', { range }) : undefined}
      busy={sending}
      footer={
        <>
          <Button variant="secondary" onClick={() => onOpenChange(false)} disabled={sending}>
            {t('Close')}
          </Button>
          <Button icon={<Send className="h-4 w-4 rtl:-scale-x-100" />} onClick={sendTest} loading={sending} disabled={!preview.data}>
            {t('Email it to me')}
          </Button>
        </>
      }
    >
      {preview.isPending ? (
        <Skeleton className="h-[480px] w-full" />
      ) : preview.isError ? (
        <ErrorState message={errorMessage(preview.error)} onRetry={() => preview.refetch()} />
      ) : (
        <div className="space-y-3 pb-3">
          <p className="text-[13px] text-ink-3">
            <span className="text-ink-2">{t('Subject')}:</span> <bdi className="text-ink">{preview.data.subject}</bdi>
          </p>
          {/* No scripts, forms or navigation: the HTML is ours, but it carries questions people typed. */}
          <iframe
            title={t('Email preview')}
            srcDoc={preview.data.html}
            sandbox=""
            className="h-[min(560px,60dvh)] w-full rounded-lg border border-line bg-white"
          />
        </div>
      )}
    </Dialog>
  );
}
