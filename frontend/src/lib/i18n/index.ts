/**
 * English / Arabic.
 *
 * Text stays written in English in the code and goes through `t()`; `ar.ts` maps each English string
 * to its Arabic version. Anything missing from `ar.ts` shows in English, so a new string never breaks
 * the page; `npm run i18n:check` lists the strings that still need a translation.
 *
 *   const { t } = useI18n();          // in components: re-renders when the language changes
 *   t('Hello, {name}', { name })      // placeholders in braces
 *
 * Outside components (validation messages, formatting), import `t` directly; it reads the current
 * language, and the component that calls those helpers re-renders through its own useI18n().
 *
 * Arabic also switches the page to right-to-left (<html dir="rtl">). Layout classes use logical
 * sides (ms-/me-/ps-/pe-/start-/end-), and arrow icons carry `rtl:-scale-x-100`.
 */
import { createElement, Fragment, useSyncExternalStore, type ReactNode } from 'react';
import { ar } from './ar';

export type Lang = 'en' | 'ar';
export const LANGUAGES: { code: Lang; label: string }[] = [
  { code: 'en', label: 'English' },
  { code: 'ar', label: 'العربية' },
];

const STORAGE_KEY = 'leadger.lang';
const listeners = new Set<() => void>();

function detect(): Lang {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === 'en' || saved === 'ar') return saved;
  } catch {
    /* private mode */
  }
  return typeof navigator !== 'undefined' && navigator.language?.toLowerCase().startsWith('ar') ? 'ar' : 'en';
}

let current: Lang = detect();

function applyToDocument(lang: Lang) {
  if (typeof document === 'undefined') return;
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === 'ar' ? 'rtl' : 'ltr';
}
applyToDocument(current);

export const getLang = () => current;
export const isRtl = () => current === 'ar';

export function setLang(lang: Lang) {
  if (lang === current) return;
  current = lang;
  try {
    localStorage.setItem(STORAGE_KEY, lang);
  } catch {
    /* private mode */
  }
  applyToDocument(lang);
  listeners.forEach((l) => l());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

type Vars = Record<string, string | number | null | undefined>;

export function t(text: string, vars?: Vars): string {
  const s = current === 'ar' ? (ar[text] ?? text) : text;
  return vars ? s.replace(/\{(\w+)\}/g, (m, k: string) => (vars[k] == null ? m : String(vars[k]))) : s;
}

/** The language a piece of text is written in: Arabic when Arabic words outnumber Latin ones. Same rule as
 * reply_language() in app/RAG/language.py, which picks the language the assistant answers in. */
export function textLang(text: string): Lang {
  const words = text.split(/\s+/);
  const isArabic = (w: string) => /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]/.test(w);
  const arabic = words.filter(isArabic).length;
  const latin = words.filter((w) => /[A-Za-z]/.test(w) && !isArabic(w)).length;
  return arabic > latin ? 'ar' : 'en';
}

/** t() in a given language instead of the interface's. Mark the text with the i18n comment so the check finds it. */
export const tIn = (lang: Lang, text: string) => (lang === 'ar' ? (ar[text] ?? text) : text);

/** Like t(), with elements in the placeholders: `tNodes('{name} will lose access.', { name: <strong>…</strong> })`,
 * so a bold name lands where the translation puts it. */
export function tNodes(text: string, vars: Record<string, ReactNode>): ReactNode {
  const s = current === 'ar' ? (ar[text] ?? text) : text;
  return s.split(/(\{\w+\})/g).map((part, i) => {
    const m = /^\{(\w+)\}$/.exec(part);
    return createElement(Fragment, { key: i }, m && m[1] in vars ? vars[m[1]] : part);
  });
}

/** Plural-aware: `tn(n, '{n} chunk', '{n} chunks')`. Arabic keys are looked up the same way. */
export function tn(n: number, one: string, many: string, vars?: Vars): string {
  return t(n === 1 ? one : many, { n: formatInt(n), ...vars });
}

/** Intl locale for dates and numbers. Arabic keeps Western digits (0-9), as the data and IDs do. */
export const locale = () => (current === 'ar' ? 'ar-u-nu-latn' : 'en');

const formatInt = (n: number) => new Intl.NumberFormat(locale()).format(n);

export function useI18n() {
  const lang = useSyncExternalStore(subscribe, getLang, getLang);
  return { lang, t, tn, setLang, dir: lang === 'ar' ? ('rtl' as const) : ('ltr' as const) };
}
