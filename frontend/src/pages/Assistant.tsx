import { t, tn, tNodes, textLang, tIn } from '@/lib/i18n';
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react';
import { ArrowUp, BookOpen, CalendarDays, Check, Copy, HeartPulse, RotateCw, SquarePen, TrendingUp, type LucideIcon } from 'lucide-react';
import { cn } from '@/lib/cn';
import { useCurrentUser } from '@/lib/auth/AuthProvider';
import { assistantApi } from '@/lib/api/services';
import { ApiError, errorMessage } from '@/lib/api/client';
import { conversationStore, type ChatMessage, type StoredConversation } from '@/lib/storage';
import { firstName, formatDate, greeting } from '@/lib/format';
import { Button } from '@/components/ui/Button';
import { LogoMark } from '@/components/layout/Logo';
import { RichText } from '@/components/assistant/RichText';
import { ApprovedIndicator, ConfidenceIndicator } from '@/components/assistant/Confidence';
import { Sources } from '@/components/assistant/Sources';
import { AskHr } from '@/components/assistant/AskHr';
import type { PreviousTurn } from '@/lib/api/types';

const MAX_LENGTH = 1000;

const SUGGESTIONS: { icon: LucideIcon; topic: string; question: string }[] = [
  { icon: CalendarDays, topic: /* i18n */ 'Leave', question: /* i18n */ 'How many annual leave days am I entitled to each year?' },
  { icon: HeartPulse, topic: /* i18n */ 'Benefits', question: /* i18n */ 'What health insurance benefits does the company provide?' },
  { icon: TrendingUp, topic: /* i18n */ 'Performance', question: /* i18n */ 'How does the performance review process work?' },
  { icon: BookOpen, topic: /* i18n */ 'Policies', question: /* i18n */ 'What should I know about the code of conduct?' },
];

const uid = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`);

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setDone(true);
          window.setTimeout(() => setDone(false), 1600);
        } catch {
          /* clipboard blocked */
        }
      }}
      className="inline-flex items-center gap-1 rounded px-1.5 py-1 text-[12px] text-ink-3 hover:bg-ink/5 hover:text-ink"
      aria-label={done ? t('Copied') : t('Copy answer')}
    >
      {done ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
      <span className="hidden sm:inline">{done ? t('Copied') : t('Copy')}</span>
    </button>
  );
}

function AssistantAvatar() {
  return (
    <span className="mt-0.5 hidden sm:block">
      <LogoMark className="h-7 w-7" />
    </span>
  );
}

function StreamingView({ text }: { text: string }) {
  return (
    <div className="flex gap-3" aria-busy>
      <AssistantAvatar />
      <div className="w-full min-w-0 max-w-[92%] sm:max-w-[80%]">
        <div className="rounded-2xl rounded-ss-md border border-line bg-surface px-4 py-3.5 shadow-card sm:px-5">
          <RichText text={text} />
          <span className="mt-1 inline-block h-4 w-1.5 animate-pulse rounded-sm bg-primary/60 align-middle" aria-hidden />
        </div>
      </div>
    </div>
  );
}

const HISTORY_TURNS = 3;

// Same band as the "Not found in documents" label in components/assistant/Confidence.tsx.
const lowConfidence = (m: ChatMessage) => typeof m.confidence === 'number' && m.confidence < 0.4;
// Greetings and thanks (no sources, full confidence) don't need an HR route; answers HR approved keep one,
// for a case the general answer doesn't cover.
const showAskHr = (m: ChatMessage) =>
  lowConfidence(m) || (m.sources?.length ?? 0) > 0 || Boolean(m.approved) || Boolean(m.hr_request_id);

/** The last answered questions, oldest first: each question with the answer right after it. */
function previousTurns(messages: ChatMessage[]): PreviousTurn[] {
  const turns: PreviousTurn[] = [];
  messages.forEach((m, i) => {
    const next = messages[i + 1];
    if (m.role === 'user' && next?.role === 'assistant' && !next.error) {
      turns.push({ question: m.content, answer: next.content });
    }
  });
  return turns.slice(-HISTORY_TURNS);
}

function MessageView({
  msg,
  question,
  onRetry,
  retrying,
  onHrSent,
}: {
  msg: ChatMessage;
  /** The employee's question this answer replies to. */
  question?: string;
  onRetry?: () => void;
  retrying?: boolean;
  onHrSent?: (requestId: string) => void;
}) {
  if (msg.role === 'user') {
    return (
      <div className="flex justify-end animate-fade-up">
        <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl rounded-ee-md bg-primary px-4 py-2.5 text-[15px] leading-relaxed text-primary-fg sm:max-w-[75%]">
          {msg.content}
        </div>
      </div>
    );
  }

  if (msg.error) {
    return (
      <div className="flex gap-3 animate-fade-up">
        <AssistantAvatar />
        <div className="w-full max-w-[85%] rounded-2xl rounded-ss-md border border-danger/20 bg-danger-soft/60 px-4 py-3 sm:max-w-[75%]">
          <p className="text-[14px] font-medium text-ink">{t('The assistant couldn’t answer that')}</p>
          <p className="mt-0.5 text-[13.5px] text-ink-2">{msg.content}</p>
          {onRetry && (
            <Button variant="secondary" size="sm" className="mt-3" onClick={onRetry} loading={retrying} icon={<RotateCw className="h-3.5 w-3.5" />}>
              {t('Try again')}
            </Button>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="flex gap-3 animate-fade-up">
      <AssistantAvatar />
      <div className="w-full min-w-0 max-w-[92%] sm:max-w-[80%]">
        <div className="rounded-2xl rounded-ss-md border border-line bg-surface px-4 py-3.5 shadow-card sm:px-5">
          <RichText text={msg.content} />
          {msg.sources && msg.sources.length > 0 && <Sources sources={msg.sources} />}
        </div>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 px-1">
          {msg.approved ? (
            <ApprovedIndicator updatedAt={msg.approved.updated_at} />
          ) : (
            typeof msg.confidence === 'number' && <ConfidenceIndicator value={msg.confidence} />
          )}
          <span className="font-mono text-2xs text-ink-3">{formatDate(msg.created_at, { timeStyle: 'short' })}</span>
          <span className="ms-auto">
            <CopyButton text={msg.content} />
          </span>
        </div>
        {question && onHrSent && showAskHr(msg) && (
          <AskHr
            question={question}
            conversationId={msg.conversation_id}
            requestId={msg.hr_request_id}
            prominent={lowConfidence(msg)}
            onSent={onHrSent}
          />
        )}
      </div>
    </div>
  );
}

/** Shown until the answer starts, in the language of the question (the answer will be in it too). */
function Thinking({ slow, question }: { slow: boolean; question: string }) {
  const lang = textLang(question);
  return (
    <div className="flex gap-3 animate-fade-up" role="status" aria-live="polite">
      <AssistantAvatar />
      <div className="rounded-2xl rounded-ss-md border border-line bg-surface px-4 py-3 shadow-card">
        <div className="flex items-center gap-3">
          <span className="flex gap-1" aria-hidden>
            {[0, 1, 2].map((i) => (
              <span key={i} className="h-1.5 w-1.5 animate-dot rounded-full bg-primary" style={{ animationDelay: `${i * 0.16}s` }} />
            ))}
          </span>
          <span className="text-[13.5px] text-ink-2" lang={lang} dir="auto">
            {tIn(lang, slow ? /* i18n */ 'Still working — detailed questions can take a little longer…' : /* i18n */ 'Checking company policies…')}
          </span>
        </div>
      </div>
    </div>
  );
}

export default function Assistant() {
  const { user } = useCurrentUser();
  const [convo, setConvo] = useState<StoredConversation>(() => conversationStore.get(user.user_id));
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState(false);
  const [slow, setSlow] = useState(false);
  const [streaming, setStreaming] = useState<string | null>(null);
  const mounted = useRef(true);
  const scroller = useRef<HTMLDivElement>(null);
  const stickToBottom = useRef(true);
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // Writes go to sessionStorage even if the page unmounts mid-request, so the answer is there on return.
  const update = useCallback(
    (fn: (c: StoredConversation) => StoredConversation) => {
      const next = fn(conversationStore.get(user.user_id));
      conversationStore.set(user.user_id, next);
      if (mounted.current) setConvo(next);
    },
    [user.user_id],
  );

  useLayoutEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: convo.messages.length > 2 ? 'smooth' : 'auto' });
  }, [convo.messages.length, pending]);

  // Follow the answer as it streams, unless the reader has scrolled up.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && streaming !== null && stickToBottom.current) el.scrollTop = el.scrollHeight;
  }, [streaming]);

  useLayoutEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }, [draft]);

  const ask = useCallback(
    async (question: string, retryOf?: string) => {
      const q = question.trim();
      if (!q || pending) return;
      setPending(true);
      setSlow(false);
      stickToBottom.current = true;
      const slowTimer = window.setTimeout(() => mounted.current && setSlow(true), 9000);
      const history = previousTurns(conversationStore.get(user.user_id).messages);

      update((c) => ({
        ...c,
        messages: retryOf
          ? c.messages.filter((m) => m.id !== retryOf)
          : [...c.messages, { id: uid(), role: 'user', content: q, created_at: new Date().toISOString() }],
      }));

      try {
        let text = '';
        const res = await assistantApi.askStream(q, conversationStore.get(user.user_id).session_id, history, (delta) => {
          if (!text) window.clearTimeout(slowTimer);
          text += delta;
          if (mounted.current) setStreaming(text);
        });
        if (mounted.current) setStreaming(null);
        update((c) => ({
          session_id: res.session_id,
          messages: [
            ...c.messages,
            {
              id: uid(),
              role: 'assistant',
              content: res.answer,
              confidence: Number(res.confidence),
              sources: res.sources ?? [],
              conversation_id: res.conversation_id,
              approved: res.approved ?? null,
              created_at: new Date().toISOString(),
            },
          ],
        }));
      } catch (err) {
        const content =
          err instanceof ApiError && err.status >= 500
            ? t('Something went wrong while preparing an answer. Please try again — if it keeps happening, your company may not have uploaded any documents yet.')
            : errorMessage(err);
        if (mounted.current) setStreaming(null);
        update((c) => ({
          ...c,
          messages: [...c.messages, { id: uid(), role: 'assistant', content, error: true, created_at: new Date().toISOString() }],
        }));
      } finally {
        window.clearTimeout(slowTimer);
        if (mounted.current) {
          setPending(false);
          setSlow(false);
          input.current?.focus();
        }
      }
    },
    [pending, update, user.user_id],
  );

  function submit() {
    const q = draft.trim();
    if (!q || pending || q.length > MAX_LENGTH) return;
    setDraft('');
    void ask(q);
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  }

  function newConversation() {
    conversationStore.clear(user.user_id);
    setConvo({ session_id: null, messages: [] });
    setDraft('');
    input.current?.focus();
  }

  const empty = convo.messages.length === 0;
  const last = convo.messages[convo.messages.length - 1];
  const tooLong = draft.length > MAX_LENGTH;

  return (
    <div className="-mx-4 -mb-16 -mt-8 flex h-[calc(100dvh-60px)] flex-col sm:-mx-6 lg:-mx-10">
      <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-3 sm:px-6 lg:px-10">
        <div className="min-w-0">
          <h1 className="font-sans text-[15px] font-semibold tracking-normal text-ink">{t('HR Assistant')}</h1>
          <p className="line-clamp-2 text-[12.5px] text-ink-3">
            {empty ? t('Answers come from your company’s HR documents. HR and administrators can see the questions you ask.') : tn(convo.messages.filter((m) => m.role === 'user').length, '{n} question in this conversation', '{n} questions in this conversation')}
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={newConversation} disabled={empty || pending} icon={<SquarePen className="h-3.5 w-3.5" />}>
          {t('New conversation')}
        </Button>
      </div>

      <div
        ref={scroller}
        className="flex-1 overflow-y-auto"
        onScroll={(e) => {
          const el = e.currentTarget;
          stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
      >
        <div className="mx-auto w-full max-w-3xl px-4 py-8 sm:px-6">
          {empty ? (
            <div className="pt-[6vh]">
              <p className="eyebrow">{t('Ask Leadger')}</p>
              <h2 className="mt-3 text-[30px] leading-tight text-ink sm:text-[36px]">
                {t('{greeting}, {name}.', { greeting: greeting(), name: firstName(user.full_name) })}
              </h2>
              <p className="mt-2 max-w-lg text-[15px] text-ink-2">
                {t('Ask anything about leave, benefits, performance reviews or company policy. Answers are drawn from the documents your HR team has published.')}
              </p>
              <div className="mt-8 grid gap-3 sm:grid-cols-2">
                {SUGGESTIONS.map((s) => (
                  <button
                    key={s.question}
                    onClick={() => void ask(t(s.question))}
                    className="group flex items-start gap-3 rounded-xl border border-line bg-surface p-4 text-start shadow-card transition-colors hover:border-primary/30 hover:bg-primary-soft/40"
                  >
                    <s.icon className="mt-0.5 h-4 w-4 shrink-0 text-ink-3 group-hover:text-primary" aria-hidden />
                    <span>
                      <span className="eyebrow block">{t(s.topic)}</span>
                      <span className="mt-1 block text-[14px] leading-snug text-ink">{t(s.question)}</span>
                    </span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="space-y-6" aria-live="polite">
              {convo.messages.map((m, i) => {
                const prevUser = [...convo.messages.slice(0, i)].reverse().find((x) => x.role === 'user');
                const canRetry = m.error && m === last && prevUser;
                return (
                  <MessageView
                    key={m.id}
                    msg={m}
                    question={prevUser?.content}
                    retrying={pending}
                    onRetry={canRetry ? () => void ask(prevUser!.content, m.id) : undefined}
                    onHrSent={(requestId) =>
                      update((c) => ({
                        ...c,
                        messages: c.messages.map((x) => (x.id === m.id ? { ...x, hr_request_id: requestId } : x)),
                      }))
                    }
                  />
                );
              })}
              {pending && (streaming === null ? <Thinking slow={slow} question={[...convo.messages].reverse().find((x) => x.role === 'user')?.content ?? ''} /> : <StreamingView text={streaming} />)}
            </div>
          )}
        </div>
      </div>

      <div className="border-t border-line bg-canvas px-4 pb-4 pt-3 sm:px-6">
        <form
          className="mx-auto max-w-3xl"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <div
            className={cn(
              'flex items-end gap-2 rounded-2xl border bg-surface p-2 ps-4 shadow-card transition-[border-color,box-shadow] focus-within:border-primary focus-within:ring-[3px] focus-within:ring-primary/15',
              tooLong ? 'border-danger' : 'border-line-strong',
            )}
          >
            <label htmlFor="question" className="sr-only">
              {t('Ask a question')}
            </label>
            <textarea
              id="question"
              ref={input}
              rows={1}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={onKeyDown}
              placeholder={t('Ask about a policy, benefit or procedure…')}
              className="max-h-[180px] min-h-[40px] flex-1 resize-none bg-transparent py-2 text-[15px] leading-relaxed text-ink placeholder:text-ink-3 focus:outline-none"
              autoFocus
              aria-describedby="composer-hint"
            />
            <Button type="submit" size="icon" className="h-10 w-10 shrink-0 rounded-xl" disabled={!draft.trim() || pending || tooLong} aria-label={t('Send question')}>
              <ArrowUp className="h-[18px] w-[18px]" />
            </Button>
          </div>
          <p id="composer-hint" className="mt-2 flex justify-between gap-3 px-1 text-2xs text-ink-3">
            <span>
              {tNodes('{enter} to send · {shiftEnter} for a new line', {
                enter: <kbd className="font-mono">Enter</kbd>,
                shiftEnter: <kbd className="font-mono">Shift + Enter</kbd>,
              })}
            </span>
            <span className={cn('tabular', tooLong ? 'text-danger' : draft.length > MAX_LENGTH * 0.8 ? '' : 'hidden sm:inline')}>
              {tooLong
                ? tn(draft.length - MAX_LENGTH, '{n} character over the limit', '{n} characters over the limit')
                : t('Answers may need confirming with HR for your situation.')}
            </span>
          </p>
        </form>
      </div>
    </div>
  );
}
