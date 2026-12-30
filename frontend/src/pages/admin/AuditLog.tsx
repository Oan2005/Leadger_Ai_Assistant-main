import { locale, t, tn } from '@/lib/i18n';
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { Download, ScrollText } from 'lucide-react';
import { auditApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import type { AuditArea, AuditEntry, AuditFilters, KnownRole } from '@/lib/api/types';
import { qk, useHasFeature } from '@/lib/queries';
import { formatDate, formatRelative } from '@/lib/format';
import { normalizeRole, roleLabel } from '@/lib/roles';
import { PageHeader } from '@/components/layout/PageHeader';
import { PeriodPicker, parsePeriod, periodParam, type Period } from '@/components/PeriodPicker';
import { UpgradeNotice } from '@/components/UpgradeNotice';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Select } from '@/components/ui/Field';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { Table, Td, Th, THead, Tr } from '@/components/ui/Table';
import { useToast } from '@/components/ui/Toast';

const AREAS: { value: AuditArea; label: string }[] = [
  { value: 'auth', label: /* i18n */ 'Sign-ins' },
  { value: 'member', label: /* i18n */ 'People and invitations' },
  { value: 'document', label: /* i18n */ 'Documents' },
  { value: 'department', label: /* i18n */ 'Departments' },
  { value: 'approved_answer', label: /* i18n */ 'Approved answers' },
  { value: 'company', label: /* i18n */ 'Company settings' },
  { value: 'export', label: /* i18n */ 'Downloads' },
];

/** The backend's app/audit.py ACTIONS, in words for the page. */
const ACTIONS: Record<string, string> = {
  'auth.signed_in': /* i18n */ 'Signed in',
  'auth.sign_in_failed': /* i18n */ 'Sign-in refused',
  'auth.password_reset': /* i18n */ 'Reset their password',
  'member.invited': /* i18n */ 'Invited someone',
  'member.invitation_revoked': /* i18n */ 'Revoked an invitation',
  'member.joined': /* i18n */ 'Joined the workspace',
  'member.updated': /* i18n */ 'Changed someone’s details',
  'member.role_changed': /* i18n */ 'Changed someone’s role',
  'member.departments_changed': /* i18n */ 'Changed someone’s departments',
  'member.removed': /* i18n */ 'Removed someone',
  'document.uploaded': /* i18n */ 'Uploaded a document',
  'document.archived': /* i18n */ 'Archived a document',
  'document.restored': /* i18n */ 'Restored a document',
  'document.deleted': /* i18n */ 'Deleted a document',
  'document.access_changed': /* i18n */ 'Changed who can see a document',
  'document.review_date_set': /* i18n */ 'Set a document’s review date',
  'document.reviewed': /* i18n */ 'Marked a document as reviewed',
  'department.created': /* i18n */ 'Created a department',
  'department.renamed': /* i18n */ 'Renamed a department',
  'department.deleted': /* i18n */ 'Deleted a department',
  'approved_answer.created': /* i18n */ 'Added an approved answer',
  'approved_answer.updated': /* i18n */ 'Changed an approved answer',
  'approved_answer.deleted': /* i18n */ 'Deleted an approved answer',
  'company.renamed': /* i18n */ 'Renamed the workspace',
  'company.report_schedule_changed': /* i18n */ 'Changed the weekly report schedule',
  'company.sso_changed': /* i18n */ 'Changed the sign-in settings',
  'company.slack_connected': /* i18n */ 'Connected Slack',
  'company.slack_disconnected': /* i18n */ 'Disconnected Slack',
  'export.downloaded': /* i18n */ 'Downloaded a CSV file',
};

const METHODS: Record<string, string> = {
  password: /* i18n */ 'With a password',
  google: /* i18n */ 'With Google',
  microsoft: /* i18n */ 'With Microsoft',
};

const EXPORTS: Record<string, string> = {
  questions: /* i18n */ 'Questions',
  policy_gaps: /* i18n */ 'Missing policies',
  hr_requests: /* i18n */ 'HR requests',
  people: /* i18n */ 'People',
  audit_log: /* i18n */ 'Audit log',
};

const FIELDS: Record<string, string> = { full_name: /* i18n */ 'Name', phone: /* i18n */ 'Phone', email: /* i18n */ 'Email' };
const ANSWER_PARTS: Record<string, string> = { answer: /* i18n */ 'Answer', questions: /* i18n */ 'Questions', active: /* i18n */ 'On or off' };

const str = (v: unknown) => (typeof v === 'string' ? v : v == null ? '' : String(v));
const list = (v: unknown) => (Array.isArray(v) ? v.map(str).filter(Boolean) : []);
const role = (v: unknown) => (v ? roleLabel(normalizeRole(v as KnownRole)) : '');
const weekday = (isoDay: unknown) =>
  typeof isoDay === 'number' ? new Intl.DateTimeFormat(locale(), { weekday: 'long', timeZone: 'UTC' }).format(new Date(Date.UTC(2024, 0, isoDay))) : '';
const departments = (v: unknown) => (list(v).length ? list(v).join(', ') : t('None'));

/** The details of an entry as short lines. Unknown keys are left out rather than shown raw. */
function describe(e: AuditEntry): string[] {
  const d = e.details ?? {};
  const out: string[] = [];
  const method = METHODS[str(d.method)];
  switch (e.action) {
    case 'auth.signed_in':
      if (method) out.push(t(method));
      break;
    case 'auth.sign_in_failed':
      if (d.reason === 'wrong_password') out.push(t('Wrong password'));
      if (d.reason === 'sso_required') out.push(t('Tried a password, but the workspace requires Google or Microsoft'));
      break;
    case 'member.invited':
    case 'member.invitation_revoked':
      if (d.role) out.push(t('Role: {role}', { role: role(d.role) }));
      if (list(d.departments).length) out.push(t('Departments: {names}', { names: departments(d.departments) }));
      if (d.resent) out.push(t('Invitation sent again'));
      if (d.email_sent === false) out.push(t('The email didn’t send'));
      break;
    case 'member.joined':
      out.push(d.via === 'domain' ? t('From the company’s email domain') : t('From an invitation'));
      if (method) out.push(t(method));
      if (d.role) out.push(t('Role: {role}', { role: role(d.role) }));
      break;
    case 'member.role_changed':
      out.push(t('{from} → {to}', { from: role(d.from), to: role(d.to) }));
      break;
    case 'member.updated':
      for (const [field, change] of Object.entries((d.changes as Record<string, unknown[]>) ?? {})) {
        const [from, to] = Array.isArray(change) ? change : [];
        out.push(`${t(FIELDS[field] ?? field)}: ${t('{from} → {to}', { from: str(from) || '—', to: str(to) || '—' })}`);
      }
      break;
    case 'member.departments_changed':
      out.push(t('{from} → {to}', { from: departments(d.was), to: departments(d.departments) }));
      break;
    case 'member.removed':
      if (d.role) out.push(t('Role: {role}', { role: role(d.role) }));
      break;
    case 'document.uploaded':
      if (typeof d.version === 'number') out.push(t('Version {n}', { n: d.version }));
      if (d.replaced) out.push(t('Replaced the earlier version'));
      if (typeof d.scanned_pages === 'number') out.push(tn(d.scanned_pages, '{n} page is a scan.', '{n} pages are scans.'));
      if (d.restricted) out.push(t('Only for: {names}', { names: departments(d.departments) }));
      break;
    case 'document.access_changed':
      out.push(d.restricted ? t('Only for: {names}', { names: departments(d.departments) }) : t('Everyone can see it'));
      break;
    case 'document.review_date_set':
      out.push(d.review_by ? t('Review by {date}', { date: formatDate(str(d.review_by)) }) : t('Review date removed'));
      break;
    case 'document.reviewed':
      if (d.next_review) out.push(t('Next review {date}', { date: formatDate(str(d.next_review)) }));
      break;
    case 'department.renamed':
      if (d.from) out.push(t('Was {name}', { name: str(d.from) }));
      break;
    case 'department.deleted':
      if (typeof d.documents_admin_only === 'number' && d.documents_admin_only > 0)
        out.push(tn(d.documents_admin_only, '{n} document is now for admins only', '{n} documents are now for admins only'));
      break;
    case 'approved_answer.updated':
      if (list(d.changed).length) out.push(t('Changed: {parts}', { parts: list(d.changed).map((p) => t(ANSWER_PARTS[p] ?? p)).join(', ') }));
      if (d.active === false) out.push(t('Turned off'));
      break;
    case 'company.renamed':
      out.push(t('{from} → {to}', { from: str(d.from) || '—', to: str(d.to) }));
      break;
    case 'company.report_schedule_changed':
      out.push(`${weekday(d.report_day)} · ${str(d.timezone) || 'UTC'}`);
      break;
    case 'company.sso_changed':
      out.push(d.sso_required ? t('Google or Microsoft sign-in required') : t('Passwords allowed'));
      out.push(d.sso_domain ? t('Joining from {domain}', { domain: str(d.sso_domain) }) : t('No joining by domain'));
      break;
    case 'company.slack_disconnected':
      if (d.by === 'slack') out.push(t('The app was removed in Slack'));
      break;
    case 'export.downloaded':
      if (EXPORTS[str(d.export)]) out.push(t(EXPORTS[str(d.export)]));
      if (typeof d.days === 'number') out.push(tn(d.days, 'Last {n} day', 'Last {n} days'));
      break;
  }
  return out;
}

function Who({ entry }: { entry: AuditEntry }) {
  const a = entry.actor;
  if (!a) return <span className="text-ink-3">{entry.action === 'auth.sign_in_failed' ? t('Someone') : t('Leadger')}</span>;
  return (
    <div className="min-w-0">
      <p className="truncate font-medium text-ink">{a.name || a.email || t('Former member')}</p>
      {a.name && a.email && (
        <p className="truncate text-[12.5px] text-ink-3">
          <bdi>{a.email}</bdi>
        </p>
      )}
    </div>
  );
}

const PAGE_FILTERS = (params: URLSearchParams): AuditFilters & { period: Period } => {
  const area = params.get('area');
  const period = parsePeriod(params.get('days'), 30);
  return {
    area: AREAS.some((a) => a.value === area) ? (area as AuditArea) : null,
    actor: params.get('actor') || null,
    days: period,
    period,
  };
};

export default function AuditLog() {
  const hasFeature = useHasFeature('audit_log');
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const { period, ...filters } = PAGE_FILTERS(params);
  const [downloading, setDownloading] = useState(false);

  const enabled = hasFeature === true;
  const actors = useQuery({ queryKey: qk.auditActors, queryFn: auditApi.actors, enabled, staleTime: 60_000, retry: 1 });
  const log = useInfiniteQuery({
    queryKey: [...qk.auditLog, filters],
    queryFn: ({ pageParam }) => auditApi.list(filters, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_before,
    enabled,
    staleTime: 15_000,
  });

  function setFilter(key: 'area' | 'actor' | 'days', value: string | null) {
    const next = new URLSearchParams(params);
    if (value === null || value === '') next.delete(key);
    else next.set(key, value);
    setParams(next, { replace: true });
  }

  async function download() {
    setDownloading(true);
    try {
      await auditApi.csv(filters);
    } catch (err) {
      toast.error('Couldn’t export', errorMessage(err));
    } finally {
      setDownloading(false);
    }
  }

  const header = (
    <PageHeader
      eyebrow={t('Manage')}
      title={t('Audit log')}
      description={t('Who did what in your workspace: sign-ins, people, documents, settings and downloads.')}
      actions={
        enabled && (
          <Button variant="secondary" loading={downloading} icon={<Download className="h-4 w-4" />} onClick={() => void download()}>
            {t('Export CSV')}
          </Button>
        )
      }
    />
  );

  if (hasFeature === false) {
    return (
      <div className="mx-auto max-w-5xl">
        {header}
        <UpgradeNotice
          title={t('The audit log is part of the Max plan')}
          description={t('See every sign-in and change in your workspace, who made it and when, and download it for your records.')}
        />
      </div>
    );
  }

  const entries = log.data?.pages.flatMap((p) => p.entries) ?? [];
  const filtered = !!(filters.area || filters.actor);

  return (
    <div className="mx-auto max-w-5xl">
      {header}

      <Card>
        <div className="flex flex-wrap items-center gap-3 px-5 py-4">
          <Select value={filters.area ?? ''} onChange={(e) => setFilter('area', e.target.value || null)} aria-label={t('What')} className="h-9 w-52">
            <option value="">{t('Everything')}</option>
            {AREAS.map((a) => (
              <option key={a.value} value={a.value}>
                {t(a.label)}
              </option>
            ))}
          </Select>
          <Select value={filters.actor ?? ''} onChange={(e) => setFilter('actor', e.target.value || null)} aria-label={t('Person')} className="h-9 w-52">
            <option value="">{t('Everyone')}</option>
            {(actors.data ?? []).map((a) => (
              <option key={a.user_id} value={a.user_id}>
                {a.name || a.email || a.user_id}
              </option>
            ))}
          </Select>
          <PeriodPicker value={period} onChange={(days) => setFilter('days', periodParam(days))} className="ms-auto" />
        </div>

        {hasFeature === undefined || log.isPending ? (
          <div className="space-y-px border-t border-line">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className="flex items-center gap-4 px-5 py-3.5">
                <Skeleton className="h-3.5 w-24" />
                <Skeleton className="h-3.5 w-36" />
                <Skeleton className="h-3.5 flex-1" />
              </div>
            ))}
          </div>
        ) : log.isError ? (
          <ErrorState message={errorMessage(log.error)} onRetry={() => void log.refetch()} />
        ) : entries.length === 0 ? (
          <EmptyState
            icon={ScrollText}
            title={filtered ? t('Nothing matches these filters') : t('Nothing recorded yet')}
            description={filtered ? t('Try another person, area or period.') : t('Sign-ins and changes show up here as they happen.')}
          />
        ) : (
          <>
            <Table>
              <THead>
                <tr>
                  <Th className="w-36">{t('When')}</Th>
                  <Th className="w-56">{t('Person')}</Th>
                  <Th>{t('What happened')}</Th>
                </tr>
              </THead>
              <tbody>
                {entries.map((e) => {
                  const lines = describe(e);
                  return (
                    <Tr key={e.id} className="align-top">
                      <Td className="whitespace-nowrap align-top">
                        <time dateTime={e.at} title={formatDate(e.at, { dateStyle: 'full', timeStyle: 'medium' })} className="text-[13px]">
                          {formatRelative(e.at)}
                        </time>
                        <p className="text-[12px] text-ink-3">{formatDate(e.at, { dateStyle: 'medium', timeStyle: 'short' })}</p>
                      </Td>
                      <Td className="max-w-[14rem] align-top">
                        <Who entry={e} />
                      </Td>
                      <Td className="align-top">
                        <p className="text-ink">
                          {t(ACTIONS[e.action] ?? e.action)}
                          {e.target?.label && (
                            <>
                              {' · '}
                              <bdi className="font-medium">{e.target.label}</bdi>
                            </>
                          )}
                        </p>
                        {lines.length > 0 && <p className="mt-0.5 text-[12.5px] text-ink-3">{lines.join(' · ')}</p>}
                        {e.ip && (
                          <p className="mt-0.5 font-mono text-[11.5px] text-ink-3">
                            <bdi>{e.ip}</bdi>
                          </p>
                        )}
                      </Td>
                    </Tr>
                  );
                })}
              </tbody>
            </Table>
            <div className="flex items-center justify-between gap-3 border-t border-line px-5 py-3 text-[13px] text-ink-3">
              <span>{tn(entries.length, '{n} entry shown', '{n} entries shown')}</span>
              {log.hasNextPage && (
                <Button variant="secondary" size="sm" loading={log.isFetchingNextPage} onClick={() => void log.fetchNextPage()}>
                  {t('Load more')}
                </Button>
              )}
            </div>
          </>
        )}
      </Card>
    </div>
  );
}
