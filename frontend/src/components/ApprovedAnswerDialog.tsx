import { t, textLang } from '@/lib/i18n';
import { useEffect, useId, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { BadgeCheck, Plus, X } from 'lucide-react';
import { approvedAnswersApi } from '@/lib/api/services';
import { ApiError, errorMessage } from '@/lib/api/client';
import type { ApprovedAnswer } from '@/lib/api/types';
import { qk } from '@/lib/queries';
import { formatNumber } from '@/lib/format';
import { cn } from '@/lib/cn';
import { Button } from '@/components/ui/Button';
import { Dialog } from '@/components/ui/Dialog';
import { Input } from '@/components/ui/Field';
import { Alert } from '@/components/ui/Feedback';
import { useToast } from '@/components/ui/Toast';

/** Limits in app/RAG/approved_answers.py. */
const MAX_QUESTIONS = 10;
const MAX_QUESTION_CHARS = 500;
const MAX_ANSWER_CHARS = 8000;

/** What a new answer starts from: a flagged question, an HR reply, or nothing. */
export interface ApprovedAnswerDraft {
  questions: string[];
  answer: string;
  source_conversation_id?: string | null;
  source_request_id?: string | null;
}

/** Shown where an approved answer was already written from this question or reply. */
export function ApprovedAnswerLink({ answerId }: { answerId: string }) {
  return (
    <Link
      to={`/approved-answers?answer=${encodeURIComponent(answerId)}`}
      className="inline-flex items-center gap-1 text-[12.5px] font-medium text-accent underline-offset-4 hover:underline"
    >
      <BadgeCheck className="h-3.5 w-3.5" aria-hidden />
      {t('Approved answer written')}
    </Link>
  );
}

const clean = (q: string) => q.replace(/\s+/g, ' ').trim();
const sameList = (a: string[], b: string[]) => a.length === b.length && a.every((q, i) => q === b[i]);

/** The 409 the server sends when another approved answer already has one of the questions. */
function duplicateOf(err: unknown): string | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const detail = (err.body as { detail?: { code?: string; question?: unknown } } | undefined)?.detail;
  return detail?.code === 'duplicate_question' && typeof detail.question === 'string' ? detail.question : null;
}

/**
 * Writes or edits an approved answer: the ways employees ask the question, and the answer they get word
 * for word. `existing` edits that answer; otherwise `draft` (if any) fills in a new one.
 */
export function ApprovedAnswerDialog({
  open,
  onOpenChange,
  existing,
  draft,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  existing?: ApprovedAnswer | null;
  draft?: ApprovedAnswerDraft | null;
  onSaved?: (answer: ApprovedAnswer) => void;
}) {
  const toast = useToast();
  const qc = useQueryClient();
  const answerId = useId();
  const questionsId = useId();
  const [questions, setQuestions] = useState<string[]>(['']);
  const [answer, setAnswer] = useState('');
  const [questionErrors, setQuestionErrors] = useState<Record<number, string>>({});
  const [answerError, setAnswerError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inputs = useRef<(HTMLInputElement | null)[]>([]);
  const focusNext = useRef<number | null>(null);

  // Fill the form each time it opens.
  useEffect(() => {
    if (!open) return;
    const start = existing ?? draft;
    setQuestions(start?.questions.length ? [...start.questions] : ['']);
    setAnswer(start?.answer ?? '');
    setQuestionErrors({});
    setAnswerError(null);
    setFormError(null);
  }, [open, existing, draft]);

  useEffect(() => {
    if (focusNext.current === null) return;
    inputs.current[focusNext.current]?.focus();
    focusNext.current = null;
  }, [questions.length]);

  function setQuestion(i: number, value: string) {
    setQuestions((qs) => qs.map((q, j) => (j === i ? value : q)));
    setQuestionErrors((errors) => {
      const rest = { ...errors };
      delete rest[i];
      return rest;
    });
  }

  function addQuestion() {
    focusNext.current = questions.length;
    setQuestions((qs) => [...qs, '']);
  }

  function removeQuestion(i: number) {
    setQuestions((qs) => (qs.length === 1 ? [''] : qs.filter((_, j) => j !== i)));
    setQuestionErrors({});
  }

  /** Checks the server would refuse anyway, shown next to the field instead of as one message. */
  function validate(cleaned: string[], text: string): boolean {
    const errors: Record<number, string> = {};
    let ok = true;
    if (!text) {
      setAnswerError(t('Write the answer.'));
      ok = false;
    } else setAnswerError(null);
    const language = text ? textLang(text) : null;
    questions.forEach((raw, i) => {
      const q = clean(raw);
      if (!q) return;
      if (q.length > MAX_QUESTION_CHARS) errors[i] = t('Keep each question under 500 characters.');
      else if (language && textLang(q) !== language) errors[i] = t('Write the questions in the same language as the answer.');
    });
    if (!cleaned.length) errors[0] = t('Add at least one question.');
    setQuestionErrors(errors);
    return ok && Object.keys(errors).length === 0;
  }

  async function save() {
    // Blank lines are dropped and a wording written twice counts once, as the server does.
    const seen = new Set<string>();
    const cleaned = questions.map(clean).filter((q) => {
      const key = q.toLowerCase();
      if (!q || seen.has(key)) return false;
      seen.add(key);
      return true;
    });
    const text = answer.trim();
    setFormError(null);
    if (!validate(cleaned, text)) return;

    setBusy(true);
    try {
      let saved: ApprovedAnswer;
      if (existing) {
        const changes: { questions?: string[]; answer?: string } = {};
        if (!sameList(cleaned, existing.questions)) changes.questions = cleaned;
        if (text !== existing.answer) changes.answer = text;
        saved = Object.keys(changes).length ? await approvedAnswersApi.update(existing.answer_id, changes) : existing;
      } else {
        saved = await approvedAnswersApi.create({
          questions: cleaned,
          answer: text,
          source_conversation_id: draft?.source_conversation_id ?? null,
          source_request_id: draft?.source_request_id ?? null,
        });
      }
      void qc.invalidateQueries({ queryKey: qk.approvedAnswers });
      if (!existing && (draft?.source_conversation_id || draft?.source_request_id)) {
        void qc.invalidateQueries({ queryKey: qk.flagged });
        void qc.invalidateQueries({ queryKey: qk.hrQueue });
      }
      toast.success(
        existing ? t('Approved answer updated') : t('Approved answer saved'),
        t('Employees asking this now get your answer.'),
      );
      onSaved?.(saved);
      onOpenChange(false);
    } catch (err) {
      const duplicate = duplicateOf(err);
      const at = duplicate === null ? -1 : questions.findIndex((q) => clean(q).toLowerCase() === duplicate.toLowerCase());
      if (at >= 0) setQuestionErrors({ [at]: errorMessage(err) });
      else setFormError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const full = questions.length >= MAX_QUESTIONS;

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      size="lg"
      busy={busy}
      title={existing ? t('Edit approved answer') : t('New approved answer')}
      description={t('Employees who ask one of these questions, or the same thing in other words, get this answer exactly as you write it.')}
      footer={
        <>
          <Button variant="secondary" onClick={() => onOpenChange(false)} disabled={busy}>
            {t('Cancel')}
          </Button>
          <Button onClick={() => void save()} loading={busy}>
            {existing ? t('Save changes') : t('Save answer')}
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        {formError && <Alert tone="error">{formError}</Alert>}

        <fieldset aria-describedby={`${questionsId}-hint`}>
          <legend className="text-[13px] font-medium text-ink">{t('Questions')}</legend>
          <p id={`${questionsId}-hint`} className="mt-0.5 text-[12.5px] text-ink-3">
            {t('Add the ways employees ask it. A question that only sounds similar, about another group, amount or situation, still gets the assistant’s own answer.')}
          </p>
          <ul className="mt-2.5 space-y-2">
            {questions.map((q, i) => {
              const error = questionErrors[i];
              return (
                <li key={i}>
                  <div className="flex items-center gap-2">
                    <Input
                      ref={(el) => {
                        inputs.current[i] = el;
                      }}
                      value={q}
                      onChange={(e) => setQuestion(i, e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault();
                          if (i === questions.length - 1 && q.trim() && !full) addQuestion();
                          else inputs.current[i + 1]?.focus();
                        }
                      }}
                      maxLength={MAX_QUESTION_CHARS + 50}
                      dir="auto"
                      placeholder={i === 0 ? t('e.g. How many days of annual leave do I get?') : t('Another way to ask it')}
                      aria-label={t('Question {n}', { n: i + 1 })}
                      aria-invalid={error ? true : undefined}
                      aria-describedby={error ? `${questionsId}-error-${i}` : undefined}
                    />
                    <Button
                      variant="ghost"
                      size="icon"
                      className="shrink-0"
                      onClick={() => removeQuestion(i)}
                      disabled={questions.length === 1 && !q}
                      aria-label={t('Remove question {n}', { n: i + 1 })}
                    >
                      <X className="h-4 w-4" />
                    </Button>
                  </div>
                  {error && (
                    <p id={`${questionsId}-error-${i}`} className="mt-1 text-[12.5px] text-danger" role="alert">
                      {error}
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
          <Button variant="ghost" size="sm" className="mt-2 -ms-2" icon={<Plus className="h-3.5 w-3.5" />} onClick={addQuestion} disabled={full}>
            {full ? t('Up to {n} wordings', { n: MAX_QUESTIONS }) : t('Add another wording')}
          </Button>
        </fieldset>

        <div className="space-y-1.5">
          <label htmlFor={answerId} className="text-[13px] font-medium text-ink">
            {t('Answer')}
          </label>
          <textarea
            id={answerId}
            value={answer}
            onChange={(e) => {
              setAnswer(e.target.value);
              setAnswerError(null);
            }}
            maxLength={MAX_ANSWER_CHARS}
            rows={8}
            dir="auto"
            aria-invalid={answerError ? true : undefined}
            aria-describedby={`${answerId}-hint`}
            placeholder={t('The answer employees will see…')}
            className={cn(
              'block w-full resize-y rounded-lg border bg-surface px-3 py-2 text-[14.5px] leading-relaxed text-ink placeholder:text-ink-3 focus:border-primary focus:outline-none focus:ring-[3px] focus:ring-primary/15',
              answerError ? 'border-danger' : 'border-line-strong',
            )}
          />
          <div id={`${answerId}-hint`} className="flex items-baseline justify-between gap-4 text-[12.5px]">
            {answerError ? (
              <p className="text-danger" role="alert">
                {answerError}
              </p>
            ) : (
              <p className="text-ink-3">{t('Write the general rule. Leave out names and details that apply to one person only.')}</p>
            )}
            <span className={cn('tabular shrink-0', answer.length > MAX_ANSWER_CHARS * 0.9 ? 'text-warn' : 'text-ink-3')}>
              {formatNumber(answer.length)} / {formatNumber(MAX_ANSWER_CHARS)}
            </span>
          </div>
        </div>
      </div>
    </Dialog>
  );
}
