import { t, tNodes } from '@/lib/i18n';
import { formatPhone } from '@/components/ui/PhoneInput';
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { Ban, MailPlus, Search, UserPlus } from 'lucide-react';
import { qk, useInvitations } from '@/lib/queries';
import { invitationsApi } from '@/lib/api/services';
import { ApiError, errorMessage } from '@/lib/api/client';
import type { Invitation, InvitationStatus, KnownRole } from '@/lib/api/types';
import { normalizeRole, roleLabel } from '@/lib/roles';
import { formatRelative, parseDate } from '@/lib/format';
import { cn } from '@/lib/cn';
import { PageHeader } from '@/components/layout/PageHeader';
import { Card } from '@/components/ui/Card';
import { Badge, type Tone } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { Input } from '@/components/ui/Field';
import { ConfirmDialog } from '@/components/ui/Dialog';
import { Pagination, Table, Td, Th, THead, Tr } from '@/components/ui/Table';
import { useToast } from '@/components/ui/Toast';
import { InviteDialog } from '@/components/people/InviteDialog';

const PAGE_SIZE = 10;
const ROLE_TONE: Record<KnownRole, Tone> = { admin: 'primary', hr: 'violet', employee: 'neutral' };

const STATUS: Record<InvitationStatus, { label: string; tone: Tone; dot: string }> = {
  pending: { label: /* i18n */ 'Pending', tone: 'warn', dot: 'bg-warn' },
  accepted: { label: /* i18n */ 'Accepted', tone: 'accent', dot: 'bg-accent' },
  expired: { label: /* i18n */ 'Expired', tone: 'neutral', dot: 'bg-ink-3' },
  revoked: { label: /* i18n */ 'Revoked', tone: 'danger', dot: 'bg-danger' },
};

type Filter = 'all' | InvitationStatus;
const FILTERS: Filter[] = ['all', 'pending', 'accepted', 'expired', 'revoked'];
const EMPTY_TITLE: Record<Filter, string> = {
  all: /* i18n */ 'No invitations yet',
  pending: /* i18n */ 'No pending invitations',
  accepted: /* i18n */ 'No accepted invitations',
  expired: /* i18n */ 'No expired invitations',
  revoked: /* i18n */ 'No revoked invitations',
};

/** Re-renders periodically so countdowns stay current and pending invitations flip to expired on time. */
function useNow(intervalMs = 30_000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return now;
}

/** The server sets the status when the list loads; a pending invitation can expire while the page is open. */
function currentStatus(inv: Invitation, now: number): InvitationStatus {
  if (inv.status !== 'pending') return inv.status;
  const expires = parseDate(inv.expires_at);
  return expires && expires.getTime() <= now ? 'expired' : 'pending';
}

function statusDetail(inv: Invitation, status: InvitationStatus) {
  switch (status) {
    case 'pending':
      return t('Expires {when}', { when: formatRelative(inv.expires_at) });
    case 'accepted':
      return t('Joined {when}', { when: formatRelative(inv.accepted_at) });
    case 'expired':
      return t('Expired {when}', { when: formatRelative(inv.expires_at) });
    case 'revoked':
      return inv.revoked_by
        ? t('Revoked {when} by {name}', { when: formatRelative(inv.revoked_at), name: inv.revoked_by })
        : t('Revoked {when}', { when: formatRelative(inv.revoked_at) });
  }
}

function LoadingRows() {
  return (
    <div className="border-t border-line" aria-busy="true" aria-label={t('Loading invitations')}>
      {Array.from({ length: 5 }).map((_, i) => (
        <div key={i} className="flex items-center gap-5 border-b border-line px-5 py-3.5 last:border-b-0">
          <div className="min-w-0 flex-1 space-y-1.5">
            <Skeleton className="h-3.5 w-52 max-w-full" />
            <Skeleton className="h-3 w-36 max-w-full" />
          </div>
          <Skeleton className="hidden h-3.5 w-28 xl:block" />
          <Skeleton className="hidden h-5 w-16 rounded-full md:block" />
          <div className="hidden w-28 space-y-1.5 sm:block">
            <Skeleton className="h-5 w-[72px] rounded-full" />
            <Skeleton className="h-3 w-24" />
          </div>
          <Skeleton className="h-8 w-8 rounded-lg sm:w-20" />
        </div>
      ))}
    </div>
  );
}

export default function Invitations() {
  const toast = useToast();
  const qc = useQueryClient();
  const invitations = useInvitations();
  const now = useNow();
  const [inviteOpen, setInviteOpen] = useState(false);
  const [revoking, setRevoking] = useState<Invitation | null>(null);
  const [revokeBusy, setRevokeBusy] = useState(false);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<Filter>('all');
  const [page, setPage] = useState(0);

  const all = useMemo(() => (invitations.data ?? []).map((inv) => ({ inv, status: currentStatus(inv, now) })), [invitations.data, now]);

  const counts = useMemo(() => {
    const c: Record<Filter, number> = { all: all.length, pending: 0, accepted: 0, expired: 0, revoked: 0 };
    all.forEach((r) => c[r.status]++);
    return c;
  }, [all]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return all
      .filter((r) => filter === 'all' || r.status === filter)
      .filter(
        ({ inv }) =>
          !q || inv.email.toLowerCase().includes(q) || (inv.phone ?? '').toLowerCase().includes(q) || (inv.invited_by ?? '').toLowerCase().includes(q),
      );
  }, [all, query, filter]);

  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const rows = filtered.slice(safePage * PAGE_SIZE, safePage * PAGE_SIZE + PAGE_SIZE);

  function chooseFilter(next: Filter) {
    setFilter(next);
    setPage(0);
  }

  function clearFilters() {
    setQuery('');
    chooseFilter('all');
  }

  async function revoke() {
    if (!revoking) return;
    const target = revoking;
    setRevokeBusy(true);
    try {
      const updated = await invitationsApi.revoke(target.id);
      qc.setQueryData<Invitation[]>(qk.invitations, (list) => list?.map((i) => (i.id === updated.id ? updated : i)));
      toast.success(t('Invitation revoked'), t('The link sent to {email} no longer works.', { email: target.email }));
      setRevoking(null);
    } catch (err) {
      toast.error(t('Couldn’t revoke invitation'), errorMessage(err));
      // 404/409 mean the list was out of date (accepted, expired or revoked elsewhere); the refetch shows the real status.
      if (err instanceof ApiError && (err.status === 404 || err.status === 409)) setRevoking(null);
    } finally {
      setRevokeBusy(false);
      void qc.invalidateQueries({ queryKey: qk.invitations });
    }
  }


  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        eyebrow={t('Manage')}
        title={t('Invitations')}
        description={t('Every invitation your workspace has sent. For security, links are shown only once, when you send the invitation; to get a new one, invite the same email again and choose “Send a new link”. Revoke a pending invitation to disable its link immediately.')}
        actions={
          <Button icon={<UserPlus className="h-4 w-4" />} onClick={() => setInviteOpen(true)}>
            {t('Invite people')}
          </Button>
        }
      />

      <Card>
        <div className="flex flex-col gap-3 px-5 py-4 xl:flex-row xl:items-center xl:justify-between">
          <div className="-mx-5 overflow-x-auto px-5 xl:mx-0 xl:px-0">
            <div role="group" aria-label={t('Filter by status')} className="inline-flex gap-0.5 rounded-lg border border-line bg-sunken p-0.5">
              {FILTERS.map((f) => {
                const active = filter === f;
                return (
                  <button
                    key={f}
                    type="button"
                    aria-pressed={active}
                    onClick={() => chooseFilter(f)}
                    className={cn(
                      'inline-flex h-8 shrink-0 items-center gap-2 rounded-md px-3 text-[13px] font-medium transition-[background-color,color,box-shadow] duration-150',
                      active ? 'bg-surface text-ink shadow-card' : 'text-ink-3 hover:text-ink',
                    )}
                  >
                    {f !== 'all' && <span className={cn('h-1.5 w-1.5 rounded-full', STATUS[f].dot)} aria-hidden />}
                    {f === 'all' ? t('All') : t(STATUS[f].label)}
                    {invitations.isSuccess ? (
                      <span className={cn('tabular text-[12px]', active ? 'text-ink-2' : 'text-ink-3')}>{counts[f]}</span>
                    ) : (
                      <span className="h-3 w-3 animate-pulse rounded bg-ink/[0.07]" aria-hidden />
                    )}
                  </button>
                );
              })}
            </div>
          </div>
          <div className="relative w-full xl:w-72">
            <Search className="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" aria-hidden />
            <Input
              type="search"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setPage(0);
              }}
              placeholder={t('Search email, phone or sender')}
              aria-label={t('Search invitations')}
              className="h-9 ps-9"
            />
          </div>
        </div>

        {invitations.isPending ? (
          <LoadingRows />
        ) : invitations.isError ? (
          <ErrorState className="border-t border-line" message={errorMessage(invitations.error)} onRetry={() => void invitations.refetch()} />
        ) : all.length === 0 ? (
          <EmptyState
            className="border-t border-line"
            icon={MailPlus}
            title={t('No invitations yet')}
            description={t('Invite teammates to your workspace. Every invitation you send is tracked here, from pending to accepted.')}
            action={
              <Button icon={<UserPlus className="h-4 w-4" />} onClick={() => setInviteOpen(true)}>
                {t('Invite people')}
              </Button>
            }
          />
        ) : filtered.length === 0 ? (
          <EmptyState
            className="border-t border-line"
            icon={Search}
            title={query.trim() ? t('No matching invitations') : t(EMPTY_TITLE[filter])}
            description={query.trim() ? t('Try a different email, phone number or sender, or another status.') : t('Invitations with this status will appear here.')}
            action={
              <Button variant="secondary" size="sm" onClick={clearFilters}>
                {t('Show all invitations')}
              </Button>
            }
          />
        ) : (
          <>
            {/* The email column takes the free width and truncates; narrower screens fold phone, role and
                status into it instead of scrolling, so the Revoke action always stays on screen. */}
            <Table>
              <THead>
                <tr>
                  <Th className="w-full">{t('Email')}</Th>
                  <Th className="hidden xl:table-cell">{t('Phone')}</Th>
                  <Th className="hidden md:table-cell">{t('Role')}</Th>
                  <Th className="hidden sm:table-cell">{t('Status')}</Th>
                  <Th className="text-end">{t('Actions')}</Th>
                </tr>
              </THead>
              <tbody>
                {rows.map(({ inv, status }) => {
                  const role = normalizeRole(inv.role);
                  return (
                    <Tr key={inv.id}>
                      <Td className="w-full min-w-[12rem] max-w-0">
                        <p className="truncate font-medium text-ink" title={inv.email}>
                          {inv.email}
                        </p>
                        <p className="truncate text-[13px] text-ink-3">
                          {inv.invited_by
                            ? t('Sent {when} by {name}', { when: formatRelative(inv.created_at), name: inv.invited_by })
                            : t('Sent {when}', { when: formatRelative(inv.created_at) })}
                        </p>
                        <p className="truncate text-[13px] text-ink-3 xl:hidden">
                          <span className="tabular"><span dir="ltr">{formatPhone(inv.phone) || t('No phone')}</span></span>
                          <span className="md:hidden"> · {roleLabel(role)}</span>
                        </p>
                        <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 sm:hidden">
                          <Badge tone={STATUS[status].tone} dot>
                            {t(STATUS[status].label)}
                          </Badge>
                          <span className="text-[12.5px] text-ink-3">{statusDetail(inv, status)}</span>
                        </div>
                      </Td>
                      <Td className="hidden whitespace-nowrap tabular xl:table-cell"><span dir="ltr">{formatPhone(inv.phone) || '—'}</span></Td>
                      <Td className="hidden md:table-cell">
                        <Badge tone={ROLE_TONE[role]}>{roleLabel(role)}</Badge>
                      </Td>
                      <Td className="hidden min-w-[11rem] sm:table-cell">
                        <Badge tone={STATUS[status].tone} dot>
                          {t(STATUS[status].label)}
                        </Badge>
                        <p className="mt-1 text-[12.5px] leading-snug text-ink-3">{statusDetail(inv, status)}</p>
                      </Td>
                      <Td className="whitespace-nowrap text-end">
                        {status === 'pending' ? (
                          <Button
                            variant="danger-ghost"
                            size="sm"
                            className="px-2 sm:px-3"
                            icon={<Ban className="h-3.5 w-3.5" />}
                            onClick={() => setRevoking(inv)}
                            aria-label={t('Revoke invitation for {email}', { email: inv.email })}
                          >
                            <span className="hidden sm:inline">{t('Revoke')}</span>
                          </Button>
                        ) : (
                          <span className="text-ink-3" aria-hidden>
                            —
                          </span>
                        )}
                      </Td>
                    </Tr>
                  );
                })}
              </tbody>
            </Table>
            <Pagination page={safePage} pageCount={pageCount} total={filtered.length} pageSize={PAGE_SIZE} onPage={setPage} noun={t('invitations')} />
          </>
        )}
      </Card>

      <p className="mt-4 text-[12.5px] text-ink-3">
        {tNodes('Accepted, expired and revoked invitations stay here as a record. People who accept appear in {link}.', {
          link: (
            <Link to="/people" className="font-medium text-primary underline-offset-4 hover:underline">
              {t('People')}
            </Link>
          ),
        })}
      </p>

      <InviteDialog open={inviteOpen} onOpenChange={setInviteOpen} />
      <ConfirmDialog
        open={!!revoking}
        onOpenChange={(o) => !o && setRevoking(null)}
        busy={revokeBusy}
        title={t('Revoke this invitation?')}
        description={
          <>
            {tNodes('The link sent to {email} will stop working immediately, so it can’t be used to create an account. You can send them a new invitation at any time.', {
              email: <strong className="font-medium text-ink">{revoking?.email}</strong>,
            })}
          </>
        }
        confirmLabel={t('Revoke invitation')}
        onConfirm={() => void revoke()}
      />
    </div>
  );
}
