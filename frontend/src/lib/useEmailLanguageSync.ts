import { useEffect, useRef } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useI18n } from '@/lib/i18n';
import { notificationsApi } from '@/lib/api/services';
import { qk, useNotificationSettings } from '@/lib/queries';
import type { Role } from '@/lib/api/types';

/** Keeps the language of Leadger's emails (weekly report, review reminders) on the one the person
 *  uses the app in: on sign-in and whenever they switch. Only admins and HR get those emails. */
export function useEmailLanguageSync(role: Role) {
  const staff = role === 'admin' || role === 'hr';
  const { lang } = useI18n();
  const qc = useQueryClient();
  const settings = useNotificationSettings(staff);
  const tried = useRef<string | null>(null);
  const current = settings.data?.language;

  useEffect(() => {
    if (!staff || !current || current === lang || tried.current === lang) return;
    tried.current = lang; // one attempt per language; a failure isn't worth retrying in a loop
    notificationsApi
      .update({ language: lang })
      .then((data) => qc.setQueryData(qk.notifications, data))
      .catch(() => {
        /* the emails keep the previous language; nothing for the person to do */
      });
  }, [staff, current, lang, qc]);
}
