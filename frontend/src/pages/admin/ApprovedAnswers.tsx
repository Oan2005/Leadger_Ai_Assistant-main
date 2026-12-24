import { t, tn, tNodes } from '@/lib/i18n';
import { useEffect, useId, useMemo, useRef, useState, type FormEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { BadgeCheck, MessageSquareText, Pencil, Plus, Search, Trash2 } from 'lucide-react';
import { approvedAnswersApi } from '@/lib/api/services';
import { ApiError, errorMessage } from '@/lib/api/client';
import type { ApprovedAnswer, ApprovedAnswerMatch } from '@/lib/api/types';
import { qk, useApprovedAnswers, useHasFeature } from '@/lib/queries';
import { formatNumber, formatRelative } from '@/lib/format';
import { cn } from '@/lib/cn';
import { PageHeader } from '@/components/layout/PageHeader';
import { ApprovedAnswerDialog } from '@/components/ApprovedAnswerDialog';
import { UpgradeNotice } from '@/components/UpgradeNotice';
import { RichText } from '@/components/assistant/RichText';
import { Card, CardHeader } from '@/components/ui/Card';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { ConfirmDialog } from '@/components/ui/Dialog';
import { Input } from '@/components/ui/Field';
import { Alert, EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { Switch } from '@/components/ui/Switch';
import { useToast } from '@/components/ui/Toast';

const isPlanRefusal = (err: unknown) =>
  err instanceof ApiError && (err.body as { detail?: { code?: string } } | undefined)?.detail?.code === 'plan_feature';

/** The answer as plain text for the collapsed preview: no markdown markers (RichText shows the full answer). */
const preview = (text: string) =>
  text
    .replace(/\*\*(.+?)\*\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/^\s*#{1,6}\s+/gm, '')
    .replace(/^\s*[-*•]\s+/gm, '• ');

const languageLabel = (language: ApprovedAnswer['language']) => (language === 'ar' ? t('Arabic') : t('English'));

/** Asks the server which approved answer an employee would get for a question, without asking the assistant. */
function TryQuestion({ answers, onEdit }: { answers: ApprovedAnswer[]; onEdit: (answer: ApprovedAnswer) => void }) {
  const id = useId();
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ question: string; match: ApprovedAnswerMatch | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const matched = result?.match ? answers.find((a) => a.answer_id === result.match?.answer_id) : undefined;

  async function submit(e: FormEvent) {
    e.preventDefault();
    const q = question.trim();
    if (!q || busy) return;
    setBusy(true);
    setError(null);
    try {
      setResult({ question: q, match: await approvedAnswersApi.try(q) });
    } catch (err) {
      setResult(null);
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="mb-5">
      <CardHeader
        title={t('Try a question')}
        description={t('Type a question the way an employee might. See whether they’d get one of your approved answers, or the assistant’s own.')}
      />
      <form onSubmit={(e) => void submit(e)} className="flex gap-2 px-5 pb-5 pt-3">
        <label htmlFor={id} className="sr-only">
          {t('Question to try')}
        </label>
        <Input
          id={id}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          maxLength={1000}
          dir="auto"
          placeholder={t('e.g. How much vacation do I have?')}
        />
        <Button type="submit" variant="secondary" loading={busy} disabled={!question.trim()}>
          {t('Try')}
        </Button>
      </form>
      {(result || error) && (
        <div className="border-t border-line px-5 py-4" aria-live="polite">
          {error ? (
            <Alert tone="error">{error}</Alert>
          ) : result?.match ? (
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <BadgeCheck className="h-4 w-4 text-accent" aria-hidden />
                <p className="text-[13.5px] font-medium text-ink">{t('Employees asking this get an approved answer')}</p>
                <Badge tone={result.match.kind === 'exact' ? 'accent' : 'primary'}>
                  {result.match.kind === 'exact' ? t('Same question') : t('Same question, other words')}
                </Badge>
              </div>
              {result.match.questions[0] && (
                <p className="mt-2 text-[13px] text-ink-3" dir="auto">
                  {t('Approved for: “{question}”', { question: result.match.questions[0] })}
                </p>
              )}
              <div dir="auto" className="mt-2 line-clamp-4 whitespace-pre-line rounded-lg border-s-2 border-accent bg-sunken px-3 py-2 text-[13.5px] leading-relaxed text-ink-2">
                {preview(result.match.answer)}
              </div>
              {matched && (
                <Button variant="ghost" size="sm" className="-ms-2 mt-2" icon={<Pencil className="h-3.5 w-3.5" />} onClick={() => onEdit(matched)}>
                  {t('Edit this answer')}
                </Button>
              )}
            </div>
          ) : (
            <div className="flex items-start gap-2">
              <MessageSquareText className="mt-0.5 h-4 w-4 shrink-0 text-ink-3" aria-hidden />
              <p className="text-[13.5px] text-ink-2">
                {t('No approved answer matches, so the assistant answers from your documents. To give your own answer, add this question to one of yours or write a new one.')}
              </p>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function AnswerCard({
  item,
  highlighted,
  toggling,
  onToggle,
  onEdit,
  onDelete,
}: {
  item: ApprovedAnswer;
  highlighted: boolean;
  toggling: boolean;
  onToggle: (active: boolean) => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const [open, setOpen] = useState(false);
  const answerId = useId();
  const [first, ...others] = item.questions;
  const updated = formatRelative(item.updated_at);

  return (
    <Card
      id={`answer-${item.answer_id}`}
      className={cn('scroll-mt-24 p-5 transition-shadow', highlighted && 'ring-2 ring-primary/40', !item.active && 'bg-sunken/40')}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
            {!item.active && <Badge>{t('Off')}</Badge>}
            <Badge tone="violet">{languageLabel(item.language)}</Badge>
          </div>
          <h2 dir="auto" className={cn('font-sans text-[15.5px] font-semibold leading-snug', item.active ? 'text-ink' : 'text-ink-2')}>
            {first}
          </h2>
          {others.length > 0 && (
            <ul className="mt-1.5 flex flex-wrap gap-1.5" aria-label={t('Other wordings')}>
              {others.map((q) => (
                <li key={q} dir="auto" className="rounded-md border border-line bg-surface px-2 py-0.5 text-[12.5px] text-ink-2">
                  {q}
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="flex shrink-0 gap-1">
          <Button variant="ghost" size="sm" icon={<Pencil className="h-3.5 w-3.5" />} onClick={onEdit}>
            {t('Edit')}
          </Button>
          <Button variant="danger-ghost" size="icon" className="h-8 w-8" onClick={onDelete} aria-label={t('Delete approved answer')}>
            <Trash2 className="h-4 w-4" />
          </Button>
        </div>
      </div>

      <div className="mt-3">
        <div id={answerId} dir="auto" className="rounded-lg border-s-2 border-accent bg-sunken px-3 py-2 text-[13.5px] leading-relaxed text-ink-2">
          {open ? <RichText text={item.answer} /> : <div className="line-clamp-3 whitespace-pre-line">{preview(item.answer)}</div>}
        </div>
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          aria-expanded={open}
          aria-controls={answerId}
          className="mt-1.5 text-[12.5px] font-medium text-primary underline-offset-4 hover:underline"
        >
          {open ? t('Hide answer') : t('Show full answer')}
        </button>
      </div>

      <div className="mt-4 flex flex-wrap items-center justify-between gap-x-6 gap-y-3 border-t border-line pt-3.5">
        <p className="text-[12.5px] text-ink-3">
          {item.use_count > 0
            ? <>{tn(item.use_count, 'Given {n} time', 'Given {n} times')} · {tNodes('last {when}', { when: <bdi>{formatRelative(item.last_used_at)}</bdi> })}</>
            : t('Not given yet')}
          {' · '}
          {item.updated_by
            ? tNodes('Updated {when} by {name}', { when: <bdi>{updated}</bdi>, name: <bdi>{item.updated_by}</bdi> })
            : tNodes('Updated {when}', { when: <bdi>{updated}</bdi> })}
        </p>
        <div className="shrink-0">
          <Switch checked={item.active} onChange={onToggle} busy={toggling} label={<span className="text-[13px]">{t('Give to employees')}</span>} />
        </div>
      </div>
    </Card>
  );
}

/** HR's approved answers: written once, given word for word to the questions they cover (Pro and Max). */
export default function ApprovedAnswers() {
  const included = useHasFeature('approved_answers');
  const answers = useApprovedAnswers(included !== false);
  const qc = useQueryClient();
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const [query, setQuery] = useState('');
  const [editing, setEditing] = useState<ApprovedAnswer | null>(null);
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState<ApprovedAnswer | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [toggling, setToggling] = useState<string | null>(null);
  const [highlight, setHighlight] = useState<string | null>(null);
  const scrolled = useRef<string | null>(null);

  const items = useMemo(() => answers.data ?? [], [answers.data]);
  const needle = query.trim().toLowerCase();
  const shown = needle
    ? items.filter((a) => a.answer.toLowerCase().includes(needle) || a.questions.some((q) => q.toLowerCase().includes(needle)))
    : items;
  const off = items.filter((a) => !a.active).length;

  // ?answer=<id> (from the flagged list and the HR inbox) scrolls to that answer and marks it for a moment.
  const target = params.get('answer');
  useEffect(() => {
    if (!target || !answers.data || scrolled.current === target) return;
    scrolled.current = target;
    const el = document.getElementById(`answer-${target}`);
    if (!el) return;
    el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    setHighlight(target);
    const timer = window.setTimeout(() => {
      setHighlight(null);
      setParams((p) => {
        p.delete('answer');
        return p;
      }, { replace: true });
    }, 2500);
    return () => window.clearTimeout(timer);
  }, [target, answers.data, setParams]);

  async function toggle(item: ApprovedAnswer, active: boolean) {
    setToggling(item.answer_id);
    try {
      await approvedAnswersApi.update(item.answer_id, { active });
      await qc.invalidateQueries({ queryKey: qk.approvedAnswers });
      toast.success(
        active ? t('Approved answer turned on') : t('Approved answer turned off'),
        active ? t('Employees asking this get your answer again.') : t('Employees asking this get the assistant’s own answer until you turn it back on.'),
      );
    } catch (err) {
      toast.error(t('Couldn’t change the answer'), errorMessage(err));
    } finally {
      setToggling(null);
    }
  }

  async function remove() {
    if (!deleting) return;
    setDeleteBusy(true);
    try {
      await approvedAnswersApi.remove(deleting.answer_id);
      await qc.invalidateQueries({ queryKey: qk.approvedAnswers });
      void qc.invalidateQueries({ queryKey: qk.flagged });
      void qc.invalidateQueries({ queryKey: qk.hrQueue });
      toast.success(t('Approved answer deleted'));
      setDeleting(null);
    } catch (err) {
      toast.error(t('Couldn’t delete the answer'), errorMessage(err));
    } finally {
      setDeleteBusy(false);
    }
  }

  const locked = included === false || isPlanRefusal(answers.error);

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        eyebrow={t('Workspace')}
        title={t('Approved answers')}
        description={t('Answers your HR team wrote once. When an employee asks one of these questions, or the same thing in other words, they get your answer word for word.')}
        actions={
          !locked && (
            <Button icon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)}>
              {t('Add approved answer')}
            </Button>
          )
        }
      />

      {locked ? (
        <UpgradeNotice
          title={t('Approved answers are part of the Pro and Max plans')}
          description={t('Correct an answer once, and employees get your wording every time the question comes up.')}
        />
      ) : (
        <>
          <TryQuestion answers={items} onEdit={setEditing} />

          {answers.isPending ? (
            <div className="space-y-4">
              {[0, 1, 2].map((i) => (
                <Skeleton key={i} className="h-44 w-full" />
              ))}
            </div>
          ) : answers.isError ? (
            <Card>
              <ErrorState message={errorMessage(answers.error)} onRetry={() => void answers.refetch()} />
            </Card>
          ) : items.length === 0 ? (
            <Card>
              <EmptyState
                icon={BadgeCheck}
                title={t('No approved answers yet')}
                description={t('Write one here, or from a flagged question or an answered HR request.')}
                action={
                  <Button variant="secondary" icon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)}>
                    {t('Add approved answer')}
                  </Button>
                }
              />
            </Card>
          ) : (
            <>
              <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <p className="text-[13px] text-ink-3" aria-live="polite">
                  {tn(items.length, '{n} approved answer', '{n} approved answers')}
                  {off > 0 && ` · ${t('{n} off', { n: formatNumber(off) })}`}
                </p>
                <div className="relative w-full sm:w-64">
                  <Search className="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" aria-hidden />
                  <Input
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder={t('Search approved answers')}
                    aria-label={t('Search approved answers')}
                    className="h-9 ps-9"
                  />
                </div>
              </div>
              {shown.length === 0 ? (
                <Card>
                  <EmptyState icon={Search} title={t('No matching answers')} description={t('Try a different word from the question or the answer.')} />
                </Card>
              ) : (
                <div className="space-y-4">
                  {shown.map((item) => (
                    <AnswerCard
                      key={item.answer_id}
                      item={item}
                      highlighted={highlight === item.answer_id}
                      toggling={toggling === item.answer_id}
                      onToggle={(active) => void toggle(item, active)}
                      onEdit={() => setEditing(item)}
                      onDelete={() => setDeleting(item)}
                    />
                  ))}
                </div>
              )}
            </>
          )}
        </>
      )}

      <ApprovedAnswerDialog
        open={creating || editing !== null}
        onOpenChange={(o) => {
          if (o) return;
          setCreating(false);
          setEditing(null);
        }}
        existing={editing}
      />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={t('Delete this approved answer?')}
        description={t('Employees asking these questions will get the assistant’s own answer again. To keep it for later, turn it off instead.')}
        confirmLabel={t('Delete')}
        onConfirm={() => void remove()}
        busy={deleteBusy}
      />
    </div>
  );
}
