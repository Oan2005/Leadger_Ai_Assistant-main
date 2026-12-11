import { t } from '@/lib/i18n';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, LifeBuoy } from 'lucide-react';
import { hrRequestsApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import { qk } from '@/lib/queries';
import { Button } from '@/components/ui/Button';

const MAX_LENGTH = 4000;

/**
 * Sends the question behind an answer to the company's HR. Prominent when the answer wasn't
 * supported by the documents; a quiet link otherwise. The employee can edit the text first:
 * HR sees their name and exactly what they send.
 */
export function AskHr({
  question,
  conversationId,
  requestId,
  prominent,
  onSent,
}: {
  question: string;
  conversationId?: string;
  requestId?: string;
  prominent: boolean;
  onSent: (requestId: string) => void;
}) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState(question);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (requestId) {
    return (
      <p className="mt-2 flex items-center gap-1.5 px-1 text-[13px] text-ink-2" role="status">
        <CheckCircle2 className="h-4 w-4 shrink-0 text-accent" aria-hidden />
        {t('Sent to HR.')}{' '}
        <Link to="/requests" className="font-medium text-primary hover:underline">
          {t('See replies in My HR requests')}
        </Link>
      </p>
    );
  }

  async function send() {
    const body = text.trim();
    if (!body) return;
    setBusy(true);
    setError(null);
    try {
      const request = await hrRequestsApi.file(body, conversationId);
      void qc.invalidateQueries({ queryKey: qk.myHrRequests });
      onSent(request.request_id);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  if (open) {
    return (
      <div className="mt-2 rounded-xl border border-line bg-surface px-4 py-3.5 shadow-card">
        <label htmlFor={`ask-hr-${conversationId ?? 'q'}`} className="text-[13px] font-medium text-ink">
          {t('Message to HR')}
        </label>
        <textarea
          id={`ask-hr-${conversationId ?? 'q'}`}
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={MAX_LENGTH}
          rows={3}
          dir="auto"
          className="mt-1.5 block w-full resize-y rounded-lg border border-line-strong bg-surface px-3 py-2 text-[14.5px] text-ink focus:border-primary focus:outline-none focus:ring-[3px] focus:ring-primary/15"
        />
        <p className="mt-1.5 text-[12.5px] text-ink-3">{t('HR will see your name and this message, and reply on the My HR requests page.')}</p>
        {error && (
          <p className="mt-1.5 text-[12.5px] text-danger" role="alert">
            {error}
          </p>
        )}
        <div className="mt-3 flex gap-2">
          <Button size="sm" onClick={() => void send()} loading={busy} disabled={!text.trim()}>
            {t('Send to HR')}
          </Button>
          <Button size="sm" variant="secondary" onClick={() => setOpen(false)} disabled={busy}>
            {t('Cancel')}
          </Button>
        </div>
      </div>
    );
  }

  if (prominent) {
    return (
      <div className="mt-2 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-sunken px-4 py-3">
        <p className="flex items-center gap-2 text-[13.5px] text-ink-2">
          <LifeBuoy className="h-4 w-4 shrink-0 text-ink-3" aria-hidden />
          {t('Your company’s documents may not cover this. HR can answer it directly.')}
        </p>
        <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
          {t('Ask HR')}
        </Button>
      </div>
    );
  }

  return (
    <button
      type="button"
      onClick={() => setOpen(true)}
      className="mt-1 px-1 text-[12.5px] font-medium text-ink-3 hover:text-primary hover:underline"
    >
      {t('Not what you needed? Ask HR')}
    </button>
  );
}
