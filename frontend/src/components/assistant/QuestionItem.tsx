import { t } from '@/lib/i18n';
import { useId, useState, type ReactNode } from 'react';
import { formatDate, formatRelative, humanize } from '@/lib/format';
import { normalizeRole, roleLabel } from '@/lib/roles';
import { Avatar } from '@/components/ui/Avatar';
import { Badge } from '@/components/ui/Badge';
import { SupportBadge } from '@/components/assistant/Confidence';
import { RichText } from '@/components/assistant/RichText';
import type { RecentActivity } from '@/lib/api/types';

/** One question: who asked, when, the topic, how well the documents supported the answer, the question and
 * the assistant's answer (expandable). `flags` adds labels next to the support level; `actions` sits under
 * the answer. */
export function QuestionItem({ item, flags, actions }: { item: RecentActivity; flags?: ReactNode; actions?: ReactNode }) {
  const [open, setOpen] = useState(false);
  const answerId = useId();
  const name = item.employee || t('Former member');
  return (
    <li className="px-5 py-4">
      <div className="flex items-center gap-3">
        <Avatar name={name} size="sm" />
        <p className="min-w-0 flex-1 truncate text-[13.5px] text-ink-2">
          <span className="font-medium text-ink">{name}</span>
          {item.role && <span className="text-ink-3"> · {roleLabel(normalizeRole(item.role))}</span>}
        </p>
        {item.topic && <Badge tone="violet">{humanize(item.topic)}</Badge>}
        <time
          dateTime={item.created_at}
          className="hidden shrink-0 text-end font-mono text-2xs text-ink-3 sm:block"
          title={formatDate(item.created_at, { dateStyle: 'medium', timeStyle: 'short' })}
        >
          {formatRelative(item.created_at)}
        </time>
      </div>
      {(item.confidence != null || flags) && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5 ps-11">
          {item.confidence != null && <SupportBadge value={item.confidence} />}
          {flags}
        </div>
      )}
      {item.question && (
        <p dir="auto" className="mt-2 ps-11 text-[14px] font-medium leading-snug text-ink">
          {item.question}
        </p>
      )}
      {item.answer && (
        <div className="mt-2 ps-11">
          <div
            id={answerId}
            dir="auto"
            className="rounded-lg border-s-2 border-line-strong bg-sunken px-3 py-2 text-[13.5px] leading-relaxed text-ink-2"
          >
            {open ? <RichText text={item.answer} /> : <div className="line-clamp-2">{item.answer}</div>}
          </div>
          <div className="mt-1.5 flex items-center gap-3">
            <button
              type="button"
              onClick={() => setOpen((o) => !o)}
              aria-expanded={open}
              aria-controls={answerId}
              className="text-[12.5px] font-medium text-primary underline-offset-4 hover:underline"
            >
              {open ? t('Hide answer') : t('Show full answer')}
            </button>
            {actions}
          </div>
        </div>
      )}
      {!item.answer && actions && <div className="mt-2 flex items-center gap-3 ps-11">{actions}</div>}
    </li>
  );
}
