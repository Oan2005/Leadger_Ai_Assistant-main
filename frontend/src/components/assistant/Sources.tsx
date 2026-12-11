import { t } from '@/lib/i18n';
import { FileText } from 'lucide-react';
import type { AnswerSource } from '@/lib/api/types';

/** "Leave_Policy.docx" -> "Leave Policy" */
function title(source: AnswerSource): string {
  const name = source.filename?.replace(/\.[^./\\]+$/, '').replace(/[_]+/g, ' ').trim();
  return name || t('Company document');
}

/** The files the answer cites, with the sections it drew on. */
export function Sources({ sources }: { sources: AnswerSource[] }) {
  return (
    <div className="mt-3 border-t border-line pt-2.5">
      <p className="font-mono text-2xs uppercase tracking-[0.1em] text-ink-3">{t('Sources')}</p>
      <ul className="mt-1.5 space-y-1.5">
        {sources.map((s) => (
          <li key={s.document_id} className="flex gap-2 text-[13px] leading-snug">
            <FileText className="mt-[2px] h-3.5 w-3.5 shrink-0 text-ink-3" aria-hidden />
            <span className="min-w-0" title={s.filename ?? undefined}>
              <span className="font-medium text-ink-2">{title(s)}</span>
              {s.sections.length > 0 && (
                <span className="block break-words text-ink-3">{s.sections.join(' · ')}</span>
              )}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
