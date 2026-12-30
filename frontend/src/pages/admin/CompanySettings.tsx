import { t } from '@/lib/i18n';
import { useState, type FormEvent, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { Copy, TriangleAlert } from 'lucide-react';
import { useAuth, useCurrentUser } from '@/lib/auth/AuthProvider';
import { companyApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import { useNamespace } from '@/lib/queries';
import { companyName } from '@/lib/storage';
import { PageHeader } from '@/components/layout/PageHeader';
import { StorageCard } from '@/components/StorageCard';
import { ReportScheduleCard } from '@/components/ReportScheduleCard';
import { SlackCard } from '@/components/SlackCard';
import { SsoSettingsCard } from '@/components/SsoSettingsCard';
import { Card, CardHeader } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Field, Input } from '@/components/ui/Field';
import { Skeleton } from '@/components/ui/Feedback';
import { ConfirmDialog } from '@/components/ui/Dialog';
import { useToast } from '@/components/ui/Toast';

function Detail({ label, value, mono, onCopy }: { label: string; value: ReactNode; mono?: boolean; onCopy?: () => void }) {
  return (
    <div className="flex flex-col gap-1 py-3.5 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
      <dt className="text-[13px] text-ink-3">{label}</dt>
      <dd className={`flex min-w-0 items-center gap-2 text-[14px] text-ink ${mono ? 'font-mono text-[13px]' : ''}`}>
        <span className="truncate">{value}</span>
        {onCopy && (
          <button onClick={onCopy} className="rounded p-1 text-ink-3 hover:bg-ink/5 hover:text-ink" aria-label={t('Copy {label}', { label })}>
            <Copy className="h-3.5 w-3.5" />
          </button>
        )}
      </dd>
    </div>
  );
}

export default function CompanySettings() {
  const { user } = useCurrentUser();
  const { endLocalSession } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const ns = useNamespace();
  const [name, setName] = useState(() => companyName.get(user.company_id) ?? '');
  const [saved, setSaved] = useState(() => companyName.get(user.company_id));
  const [renameError, setRenameError] = useState<string | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const copy = async (v: string, what: string) => {
    try {
      await navigator.clipboard.writeText(v);
      toast.info(t('{what} copied', { what: t(what) }));
    } catch {
      /* blocked */
    }
  };

  async function rename(e: FormEvent) {
    e.preventDefault();
    const next = name.trim();
    if (!next) return setRenameError(t('Enter a company name.'));
    if (next.length > 80) return setRenameError(t('Keep the name under 80 characters.'));
    setRenaming(true);
    setRenameError(null);
    try {
      const updated = await companyApi.rename(next);
      companyName.set(user.company_id, updated);
      setSaved(updated);
      setName(updated);
      toast.success('Company name updated', updated);
    } catch (err) {
      setRenameError(errorMessage(err));
    } finally {
      setRenaming(false);
    }
  }

  async function deleteWorkspace() {
    setDeleting(true);
    try {
      await companyApi.remove();
      endLocalSession(/* i18n */ 'Your workspace was deleted.');
      navigate('/sign-in', { replace: true });
    } catch (err) {
      toast.error('Couldn’t delete the workspace', errorMessage(err));
      setDeleting(false);
    }
  }

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader eyebrow={t('Manage')} title={t('Company')} description={t('Your workspace identity, knowledge base and account-level actions.')} />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_300px]">
        <div className="space-y-6">
          <Card>
            <CardHeader title={t('Company name')} description={t('Shown in your team’s workspace and on invitation emails.')} />
            <form onSubmit={rename} noValidate className="px-5 pb-5 pt-4">
              <Field label={t('Name')} error={renameError} hint={!saved ? t('Leadger’s API doesn’t return the current name, so set it here to display it across the app.') : undefined}>
                {(p) => <Input {...p} value={name} onChange={(e) => setName(e.target.value)} placeholder={t('Your company name')} autoComplete="organization" />}
              </Field>
              <div className="mt-4 flex justify-end">
                <Button type="submit" loading={renaming} disabled={!name.trim() || name.trim() === saved}>
                  {t('Save name')}
                </Button>
              </div>
            </form>
          </Card>

          <ReportScheduleCard />

          <SsoSettingsCard />

          <SlackCard />

          <Card>
            <CardHeader title={t('Workspace details')} description={t('Identifiers support may ask for.')} />
            <dl className="divide-y divide-line px-5 pb-2 pt-2">
              <Detail
                label={t('Workspace ID')}
                mono
                value={ns.isPending ? <Skeleton className="h-4 w-32" /> : ns.isError ? 'Unavailable' : ns.data}
                onCopy={ns.data ? () => void copy(ns.data, /* i18n */ 'Workspace ID') : undefined}
              />
              <Detail label={t('Company ID')} mono value={user.company_id} onCopy={() => void copy(user.company_id, /* i18n */ 'Company ID')} />
              <Detail label={t('Data isolation')} value={t('Private knowledge base for this company only')} />
            </dl>
          </Card>

          <Card className="border-danger/25">
            <CardHeader title={<span className="text-danger">{t('Delete workspace')}</span>} description={t('Permanently removes your company, its knowledge base and every indexed document.')} />
            <div className="flex flex-col gap-4 px-5 pb-5 pt-4 sm:flex-row sm:items-center sm:justify-between">
              <p className="flex items-start gap-2 text-[13px] text-ink-2">
                <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden />
                {user.is_owner
                  ? t('This can’t be undone. Everyone in the workspace loses access.')
                  : t('Only the person who registered this company can delete the workspace.')}
              </p>
              {user.is_owner && (
                <Button variant="danger" onClick={() => setDeleteOpen(true)} disabled={!ns.data}>
                  {t('Delete workspace')}
                </Button>
              )}
            </div>
          </Card>
        </div>

        <StorageCard className="h-fit" />
      </div>

      <ConfirmDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        busy={deleting}
        title={t('Delete this workspace?')}
        description={t('Your company record, knowledge base and all indexed documents will be permanently deleted, and you’ll be signed out.')}
        confirmLabel={t('Delete permanently')}
        confirmText={ns.data}
        onConfirm={() => void deleteWorkspace()}
      />
    </div>
  );
}
