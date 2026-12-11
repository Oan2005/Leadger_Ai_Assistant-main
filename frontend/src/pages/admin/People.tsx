import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { MoreHorizontal, Pencil, Search, Trash2, UserPlus, Users } from 'lucide-react';
import { useCurrentUser } from '@/lib/auth/AuthProvider';
import { usePeople, qk } from '@/lib/queries';
import { peopleApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import type { CompanyMember, KnownRole } from '@/lib/api/types';
import { normalizeRole, ROLE_LABEL } from '@/lib/roles';
import { formatDate } from '@/lib/format';
import { PageHeader } from '@/components/layout/PageHeader';
import { Card } from '@/components/ui/Card';
import { Avatar } from '@/components/ui/Avatar';
import { Badge, type Tone } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { Input, Select } from '@/components/ui/Field';
import { ConfirmDialog } from '@/components/ui/Dialog';
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from '@/components/ui/Menu';
import { Pagination, Table, Td, Th, THead, Tr } from '@/components/ui/Table';
import { useToast } from '@/components/ui/Toast';
import { InviteDialog } from '@/components/people/InviteDialog';
import { EditMemberDialog } from '@/components/people/EditMemberDialog';

const PAGE_SIZE = 10;
const ROLE_TONE: Record<KnownRole, Tone> = { admin: 'primary', hr: 'violet', employee: 'neutral' };

export default function People() {
  const { user } = useCurrentUser();
  const toast = useToast();
  const qc = useQueryClient();
  const people = usePeople();
  const [inviteOpen, setInviteOpen] = useState(false);
  const [editing, setEditing] = useState<CompanyMember | null>(null);
  const [removing, setRemoving] = useState<CompanyMember | null>(null);
  const [removeBusy, setRemoveBusy] = useState(false);
  const [query, setQuery] = useState('');
  const [roleFilter, setRoleFilter] = useState<'all' | KnownRole>('all');
  const [page, setPage] = useState(0);

  const members = people.data ?? [];
  const counts = useMemo(() => {
    const c = { admin: 0, hr: 0, employee: 0 };
    members.forEach((m) => c[normalizeRole(m.role)]++);
    return c;
  }, [members]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return members
      .filter((m) => roleFilter === 'all' || normalizeRole(m.role) === roleFilter)
      .filter((m) => !q || m.full_name.toLowerCase().includes(q) || m.email.toLowerCase().includes(q) || (m.phone ?? '').includes(q))
      .sort((a, b) => (a.user_id === user.user_id ? -1 : b.user_id === user.user_id ? 1 : a.full_name.localeCompare(b.full_name)));
  }, [members, query, roleFilter, user.user_id]);

  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const rows = filtered.slice(safePage * PAGE_SIZE, safePage * PAGE_SIZE + PAGE_SIZE);
  const showJoined = members.some((m) => m.created_at);

  async function remove() {
    if (!removing) return;
    setRemoveBusy(true);
    try {
      await peopleApi.remove(removing.user_id);
      await qc.invalidateQueries({ queryKey: qk.people });
      toast.success('Member removed', `${removing.full_name || removing.email} no longer has access.`);
      setRemoving(null);
    } catch (err) {
      toast.error('Couldn’t remove member', errorMessage(err));
    } finally {
      setRemoveBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        eyebrow="Manage"
        title="People"
        description="Everyone with access to your workspace. Invite colleagues and choose what each person can do."
        actions={
          <Button icon={<UserPlus className="h-4 w-4" />} onClick={() => setInviteOpen(true)}>
            Invite people
          </Button>
        }
      />

      <Card>
        <div className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-[13px] text-ink-3" aria-live="polite">
            {people.isSuccess ? (
              <>
                <span>
                  <strong className="font-semibold text-ink tabular">{members.length}</strong> members
                </span>
                <span>
                  <span className="tabular">{counts.admin}</span> admin · <span className="tabular">{counts.hr}</span> HR · <span className="tabular">{counts.employee}</span> employees
                </span>
              </>
            ) : (
              <Skeleton className="h-4 w-48" />
            )}
          </div>
          <div className="flex gap-2">
            <div className="relative flex-1 sm:w-64 sm:flex-none">
              <Search className="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" aria-hidden />
              <Input
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setPage(0);
                }}
                placeholder="Search people"
                aria-label="Search people"
                className="h-9 ps-9"
              />
            </div>
            <Select
              value={roleFilter}
              onChange={(e) => {
                setRoleFilter(e.target.value as typeof roleFilter);
                setPage(0);
              }}
              aria-label="Filter by role"
              className="h-9 w-36"
            >
              <option value="all">All roles</option>
              <option value="admin">Administrators</option>
              <option value="hr">HR</option>
              <option value="employee">Employees</option>
            </Select>
          </div>
        </div>

        {people.isPending ? (
          <div className="space-y-px border-t border-line">
            {Array.from({ length: 5 }).map((_, i) => (
              <div key={i} className="flex items-center gap-3 px-5 py-3.5">
                <Skeleton className="h-9 w-9 rounded-full" />
                <div className="flex-1 space-y-1.5">
                  <Skeleton className="h-3.5 w-40" />
                  <Skeleton className="h-3 w-56" />
                </div>
                <Skeleton className="h-5 w-16 rounded-full" />
              </div>
            ))}
          </div>
        ) : people.isError ? (
          <ErrorState message={errorMessage(people.error)} onRetry={() => void people.refetch()} />
        ) : members.length === 0 ? (
          <EmptyState
            icon={Users}
            title="No one here yet"
            description="Invite your colleagues so they can start asking questions."
            action={<Button icon={<UserPlus className="h-4 w-4" />} onClick={() => setInviteOpen(true)}>Invite people</Button>}
          />
        ) : filtered.length === 0 ? (
          <EmptyState icon={Search} title="No matching people" description="Try a different name, email or role." />
        ) : (
          <>
            <Table>
              <THead>
                <tr>
                  <Th>Name</Th>
                  <Th className="hidden md:table-cell">Phone</Th>
                  {showJoined && <Th className="hidden lg:table-cell">Joined</Th>}
                  <Th>Role</Th>
                  <Th className="w-12">
                    <span className="sr-only">Actions</span>
                  </Th>
                </tr>
              </THead>
              <tbody>
                {rows.map((m) => {
                  const role = normalizeRole(m.role);
                  const self = m.user_id === user.user_id;
                  return (
                    <Tr key={m.user_id}>
                      <Td>
                        <div className="flex items-center gap-3">
                          <Avatar name={m.full_name || m.email} seed={m.user_id} />
                          <div className="min-w-0">
                            <p className="truncate font-medium text-ink">
                              {m.full_name || '—'} {self && <span className="ms-1 text-[12px] font-normal text-ink-3">(you)</span>}
                            </p>
                            <p className="truncate text-[13px] text-ink-3">{m.email}</p>
                          </div>
                        </div>
                      </Td>
                      <Td className="hidden whitespace-nowrap tabular md:table-cell">{m.phone || '—'}</Td>
                      {showJoined && <Td className="hidden whitespace-nowrap lg:table-cell">{formatDate(m.created_at)}</Td>}
                      <Td>
                        <Badge tone={ROLE_TONE[role]}>{ROLE_LABEL[role]}</Badge>
                      </Td>
                      <Td className="text-end">
                        <Menu>
                          <MenuTrigger asChild>
                            <Button variant="ghost" size="icon" className="h-8 w-8" aria-label={`Actions for ${m.full_name || m.email}`}>
                              <MoreHorizontal className="h-4 w-4" />
                            </Button>
                          </MenuTrigger>
                          <MenuContent>
                            <MenuItem icon={<Pencil />} onSelect={() => setEditing(m)}>
                              Edit details
                            </MenuItem>
                            <MenuSeparator />
                            <MenuItem icon={<Trash2 />} tone="danger" disabled={self} onSelect={() => setRemoving(m)}>
                              Remove from workspace
                            </MenuItem>
                          </MenuContent>
                        </Menu>
                      </Td>
                    </Tr>
                  );
                })}
              </tbody>
            </Table>
            <Pagination page={safePage} pageCount={pageCount} total={filtered.length} pageSize={PAGE_SIZE} onPage={setPage} noun="people" />
          </>
        )}
      </Card>

      <p className="mt-4 text-[12.5px] text-ink-3">
        People appear here once they accept their invitation and create an account. Track or revoke pending invitations in{' '}
        <Link to="/invitations" className="font-medium text-primary underline-offset-4 hover:underline">
          Invitations
        </Link>
        .
      </p>

      <InviteDialog open={inviteOpen} onOpenChange={setInviteOpen} />
      <EditMemberDialog member={editing} isSelf={editing?.user_id === user.user_id} onClose={() => setEditing(null)} />
      <ConfirmDialog
        open={!!removing}
        onOpenChange={(o) => !o && setRemoving(null)}
        busy={removeBusy}
        title="Remove this member?"
        description={
          <>
            <strong className="font-medium text-ink">{removing?.full_name || removing?.email}</strong> will lose access to Leadger immediately and their sign-in will be deleted. To
            bring them back, send a new invitation.
          </>
        }
        confirmLabel="Remove member"
        onConfirm={() => void remove()}
      />
    </div>
  );
}
