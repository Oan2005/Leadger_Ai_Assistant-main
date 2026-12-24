import { t, tn, tNodes } from '@/lib/i18n';
import { useState, type FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Building2, Pencil, Plus, Trash2 } from 'lucide-react';
import { departmentsApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import type { Department } from '@/lib/api/types';
import { qk, useDepartments, useHasFeature } from '@/lib/queries';
import { Dialog } from '@/components/ui/Dialog';
import { Button, ButtonLink } from '@/components/ui/Button';
import { Input } from '@/components/ui/Field';
import { Alert, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { useToast } from '@/components/ui/Toast';

const MAX_NAME = 60;

/** Add, rename and delete the company's departments (admins, Max plan). After a downgrade the list stays
 *  readable, since restrictions made before still apply. */
export function ManageDepartmentsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const departments = useDepartments(open);
  const allowed = useHasFeature('department_documents') !== false;
  const list = departments.data ?? [];
  const [name, setName] = useState('');
  const [editing, setEditing] = useState<{ id: string; name: string } | null>(null);
  const [deleting, setDeleting] = useState<Department | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Department names show on the people, invitations and documents pages too.
  const refresh = () => {
    for (const queryKey of [qk.departments, qk.people, qk.documents, qk.invitations]) void qc.invalidateQueries({ queryKey });
  };

  function close(o: boolean) {
    if (!o) {
      setName('');
      setEditing(null);
      setDeleting(null);
      setError(null);
    }
    onOpenChange(o);
  }

  async function add(e: FormEvent) {
    e.preventDefault();
    const clean = name.trim();
    if (!clean) return setError(t('Name the department.'));
    setBusy('new');
    setError(null);
    try {
      await departmentsApi.create(clean);
      setName('');
      refresh();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function rename(e: FormEvent) {
    e.preventDefault();
    if (!editing) return;
    const clean = editing.name.trim();
    if (!clean) return setError(t('Name the department.'));
    setBusy(editing.id);
    setError(null);
    try {
      await departmentsApi.rename(editing.id, clean);
      setEditing(null);
      refresh();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function remove(d: Department) {
    setBusy(d.department_id);
    setError(null);
    try {
      const adminOnly = await departmentsApi.remove(d.department_id);
      setDeleting(null);
      refresh();
      toast.success(
        'Department deleted',
        adminOnly
          ? tn(adminOnly, '{n} document only this department could see is now visible to admins and HR only.', '{n} documents only this department could see are now visible to admins and HR only.')
          : t('{name} was deleted.', { name: d.name }),
      );
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={close}
      busy={busy !== null}
      size="lg"
      title={t('Departments')}
      description={t('Put people in departments, then choose which departments get answers from a document. Admins and HR always see every document.')}
      footer={<Button onClick={() => close(false)}>{t('Done')}</Button>}
    >
      <div className="space-y-4 pb-4">
        {!allowed &&
          (list.length ? (
            <Alert tone="warn" title={t('Your plan no longer includes department documents')}>
              {t('Documents restricted before still are. You can make them visible to everyone again, but changing departments needs the Max plan.')}
            </Alert>
          ) : (
            <Alert
              tone="info"
              title={t('Department documents are part of the Max plan')}
              action={
                <ButtonLink to="/settings/plan" size="sm" variant="secondary">
                  {t('See plans')}
                </ButtonLink>
              }
            >
              {t('Keep manager-only or team-only policies out of everyone else’s answers.')}
            </Alert>
          ))}
        {error && <Alert tone="error">{error}</Alert>}

        {allowed && (
          <form onSubmit={(e) => void add(e)} className="flex gap-2">
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={MAX_NAME}
              placeholder={t('e.g. Managers')}
              aria-label={t('New department name')}
              autoFocus
            />
            <Button type="submit" variant="secondary" icon={<Plus className="h-4 w-4" />} loading={busy === 'new'}>
              {t('Add')}
            </Button>
          </form>
        )}

        {departments.isPending ? (
          <div className="space-y-2">
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} className="h-12 w-full" />
            ))}
          </div>
        ) : departments.isError ? (
          <ErrorState className="py-6" message={errorMessage(departments.error)} onRetry={() => void departments.refetch()} />
        ) : list.length === 0 ? (
          allowed && (
            <div className="flex flex-col items-center rounded-lg border border-dashed border-line-strong px-6 py-8 text-center">
              <Building2 className="h-5 w-5 text-ink-3" aria-hidden />
              <p className="mt-2 font-medium text-ink">{t('No departments yet')}</p>
              <p className="mt-1 text-[13px] text-ink-3">{t('Add one, such as Managers or Sales. Until you restrict a document, everyone gets answers from it.')}</p>
            </div>
          )
        ) : (
          <ul className="divide-y divide-line rounded-lg border border-line">
            {list.map((d) =>
              editing?.id === d.department_id ? (
                <li key={d.department_id} className="px-4 py-3">
                  <form onSubmit={(e) => void rename(e)} className="flex gap-2">
                    <Input
                      value={editing.name}
                      onChange={(e) => setEditing({ id: d.department_id, name: e.target.value })}
                      maxLength={MAX_NAME}
                      aria-label={t('Department name')}
                      autoFocus
                      className="h-9"
                    />
                    <Button type="button" size="sm" variant="ghost" className="h-9" onClick={() => setEditing(null)} disabled={busy === d.department_id}>
                      {t('Cancel')}
                    </Button>
                    <Button type="submit" size="sm" className="h-9" loading={busy === d.department_id}>
                      {t('Save')}
                    </Button>
                  </form>
                </li>
              ) : deleting?.department_id === d.department_id ? (
                <li key={d.department_id} className="bg-danger-soft/40 px-4 py-3">
                  <p className="text-[13.5px] text-ink">
                    {tNodes('Delete {name}?', { name: <bdi className="font-medium">{d.name}</bdi> })}
                  </p>
                  <p className="mt-0.5 text-[12.5px] text-ink-2">
                    {t('Its members lose access to documents only this department could see. Those documents stay restricted: if no other department can see them, only admins and HR will.')}
                  </p>
                  <div className="mt-2.5 flex justify-end gap-2">
                    <Button size="sm" variant="ghost" onClick={() => setDeleting(null)} disabled={busy === d.department_id}>
                      {t('Cancel')}
                    </Button>
                    <Button size="sm" variant="danger" loading={busy === d.department_id} onClick={() => void remove(d)}>
                      {t('Delete department')}
                    </Button>
                  </div>
                </li>
              ) : (
                <li key={d.department_id} className="flex items-center gap-3 px-4 py-2.5">
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-medium text-ink">
                      <bdi>{d.name}</bdi>
                    </p>
                    <p className="text-[12.5px] text-ink-3">
                      {tn(d.members, '{n} person', '{n} people')} · {tn(d.documents, '{n} document', '{n} documents')}
                    </p>
                  </div>
                  {allowed && (
                    <div className="flex shrink-0 gap-1">
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8"
                        aria-label={t('Rename {name}', { name: d.name })}
                        onClick={() => {
                          setDeleting(null);
                          setError(null);
                          setEditing({ id: d.department_id, name: d.name });
                        }}
                      >
                        <Pencil className="h-4 w-4" />
                      </Button>
                      <Button
                        variant="danger-ghost"
                        size="icon"
                        className="h-8 w-8"
                        aria-label={t('Delete {name}', { name: d.name })}
                        onClick={() => {
                          setEditing(null);
                          setError(null);
                          setDeleting(d);
                        }}
                      >
                        <Trash2 className="h-4 w-4" />
                      </Button>
                    </div>
                  )}
                </li>
              ),
            )}
          </ul>
        )}
      </div>
    </Dialog>
  );
}
