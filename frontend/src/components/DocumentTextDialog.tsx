import { t } from '@/lib/i18n';
import { FileText } from 'lucide-react';
import { cn } from '@/lib/cn';
import { errorMessage } from '@/lib/api/client';
import type { CompanyDocument, DocumentContent } from '@/lib/api/types';
import { useDocumentContent } from '@/lib/queries';
import { Dialog } from '@/components/ui/Dialog';
import { Alert, EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';

/** The headings a section adds to the one before it, so "Leave > Annual" then "Leave > Sick" shows "Leave" once. */
function newHeadings(sections: DocumentContent['sections'], i: number): { text: string; level: number }[] {
  const previous = sections[i - 1]?.headings ?? [];
  const path = sections[i].headings;
  let same = 0;
  while (same < path.length && path[same] === previous[same]) same++;
  return path.slice(same).map((text, n) => ({ text, level: same + n }));
}

function DocumentText({ sections }: { sections: DocumentContent['sections'] }) {
  return (
    <div className="space-y-4">
      {sections.map((section, i) => (
        <section key={i} className="space-y-2">
          {newHeadings(sections, i).map(({ text, level }) => (
            <h3
              key={level}
              dir="auto"
              className={cn('text-start font-medium text-ink', level === 0 ? 'font-serif text-[18px]' : level === 1 ? 'pt-1 text-[15.5px]' : 'text-[14px]')}
            >
              {text}
            </h3>
          ))}
          {section.passages.map((passage, n) => (
            // Each document decides its own direction, whatever the interface language.
            <p key={n} dir="auto" className="whitespace-pre-line break-words text-start text-[14px] leading-relaxed text-ink-2">
              {passage}
            </p>
          ))}
        </section>
      ))}
    </div>
  );
}

/** What the assistant reads from a document, section by section (admins and HR). */
export function DocumentTextDialog({ doc, onClose }: { doc: CompanyDocument | null; onClose: () => void }) {
  const content = useDocumentContent(doc?.document_id);
  return (
    <Dialog
      open={!!doc}
      onOpenChange={(open) => !open && onClose()}
      size="lg"
      title={doc?.filename ?? ''}
      description={doc && t('Version {version}', { version: doc.version })}
    >
      <Alert tone="info">
        {t('This is the text the assistant answers from, not the original file: images and page layout aren’t kept, and tables are written out as sentences. If something here is wrong, the assistant’s answers can be wrong too.')}
      </Alert>
      {doc?.status === 'archived' && (
        <Alert tone="warn" className="mt-3">
          {t('This document is archived, so it doesn’t inform answers right now.')}
        </Alert>
      )}
      <div
        role="region"
        aria-label={t('Text of {file}', { file: doc?.filename ?? '' })}
        aria-busy={content.isPending}
        tabIndex={0}
        className="mb-4 mt-4 max-h-[60dvh] min-h-[180px] overflow-y-auto rounded-lg border border-line px-5 py-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
      >
        {content.isPending ? (
          <div className="space-y-3">
            {['w-1/2', 'w-full', 'w-full', 'w-3/4'].map((width, i) => (
              <Skeleton key={i} className={cn('h-4', width)} />
            ))}
          </div>
        ) : content.isError ? (
          <ErrorState className="py-6" message={errorMessage(content.error)} onRetry={() => void content.refetch()} />
        ) : content.data.sections.length === 0 ? (
          <EmptyState icon={FileText} title={t('No text to show')} description={t('The assistant has no text from this document.')} />
        ) : (
          <DocumentText sections={content.data.sections} />
        )}
      </div>
    </Dialog>
  );
}
