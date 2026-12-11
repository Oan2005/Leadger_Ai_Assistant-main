import { locale, t } from '@/lib/i18n';

export const formatNumber = (n: number | null | undefined) => (n == null ? '—' : new Intl.NumberFormat(locale()).format(n));

export const formatPercent = (fraction: number | null | undefined, digits = 0) =>
  fraction == null ? '—' : `${(fraction * 100).toFixed(digits)}%`;

export function formatDuration(ms: number | null | undefined) {
  if (ms == null) return '—';
  if (ms < 1000) return t('{n} ms', { n: Math.round(ms) });
  return t('{n} s', { n: (ms / 1000).toFixed(ms < 10_000 ? 1 : 0) });
}

export function parseDate(value: string | null | undefined): Date | null {
  if (!value) return null;
  const d = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T00:00:00`) : new Date(value);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function formatDate(value: string | null | undefined, opts: Intl.DateTimeFormatOptions = { dateStyle: 'medium' }) {
  const d = parseDate(value);
  return d ? new Intl.DateTimeFormat(locale(), opts).format(d) : '—';
}

export function formatRelative(value: string | null | undefined) {
  const d = parseDate(value);
  if (!d) return '—';
  const diff = (d.getTime() - Date.now()) / 1000;
  const rtf = new Intl.RelativeTimeFormat(locale(), { numeric: 'auto' });
  const abs = Math.abs(diff);
  if (abs < 60) return t('just now');
  if (abs < 3600) return rtf.format(Math.round(diff / 60), 'minute');
  if (abs < 86400) return rtf.format(Math.round(diff / 3600), 'hour');
  if (abs < 86400 * 7) return rtf.format(Math.round(diff / 86400), 'day');
  return formatDate(value);
}

/** "annual_leave" → "Annual leave" */
export function humanize(value: string | null | undefined) {
  if (!value) return t('Unclassified');
  const s = value.replace(/[_-]+/g, ' ').trim();
  if (s.length <= 3 && s === s.toUpperCase()) return s;
  // Topic, department and sentiment labels from the analysis are translated like any other text.
  return t(s.charAt(0).toUpperCase() + s.slice(1).toLowerCase());
}

export function initials(name: string | null | undefined) {
  const parts = (name ?? '').trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return '?';
  return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase();
}

export const firstName = (name: string | null | undefined) => (name ?? '').trim().split(/\s+/)[0] || t('there');

export function greeting(date = new Date()) {
  const h = date.getHours();
  if (h < 12) return t('Good morning');
  if (h < 18) return t('Good afternoon');
  return t('Good evening');
}

export function fileExtension(name: string) {
  const i = name.lastIndexOf('.');
  return i > 0 ? name.slice(i + 1).toLowerCase() : '';
}

export function formatBytes(bytes: number) {
  if (bytes < 1024) return t('{n} B', { n: bytes });
  if (bytes < 1024 ** 2) return t('{n} KB', { n: (bytes / 1024).toFixed(0) });
  return t('{n} MB', { n: (bytes / 1024 ** 2).toFixed(1) });
}

export const slugify = (s: string) =>
  s
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 40);
