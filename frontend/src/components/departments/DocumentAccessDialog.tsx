import { locale, t } from '@/lib/i18n';
import { useEffect, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Globe, Lock } from 'lucide-react';
import { cn } from '@/lib/cn';
import { documentsApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import type { CompanyDocument, Department } from '@/lib/api/types';
import { qk, useDepartments, useHasFeature } from '@/lib/queries';
import { Dialog } from '@/components/ui/Dialog';
import { Button, ButtonLink } from '@/components/ui/Button';
import { Alert } from '@/components/ui/Feedback';
import { useToast } from '@/components/ui/Toast';
import { DepartmentPicker, departmentNames } from './DepartmentPicker';

export const joinNames = (names: string[]) => names.join(locale().startsWith('ar') ? '، ' : ', ');

/** Everyone, or only some departments: two radio cards. `restrictDisabled` disables the second (plan);
 *  `compact` leaves out the explanations. */
export function AccessChoice({
  restricted,
  onChange,
  restrictDisabled,
  compact,
}: {
  restricted: boolean;
  onChange: (restricted: boolean) => void;
  restrictDisabled?: boolean;
  compact?: boolean;
}) {
  const options = [
    { value: false, icon: Globe, title: t('Everyone in the company'), body: t('Every member gets answers from it.') },
    { value: true, icon: Lock, title: t('Only some departments'), body: t('Their members, admins and HR get answers from it.') },
  ];
  return (
    <div role="radiogroup" aria-label={t('Who gets answers from it')} className="grid gap-2 sm:grid-cols-2">
      {options.map(({ value, icon: Icon, title, body }) => {
        const on = restricted === value;
        const disabled = value && restrictDisabled && !on;
        return (
          <button
            key={String(value)}
            type="button"
            role="radio"
            aria-checked={on}
            disabled={disabled}
            onClick={() => onChange(value)}
            className={cn(
              'flex items-start gap-3 rounded-lg border px-3.5 py-3 text-start transition-colors focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-primary/15 disabled:cursor-not-allowed disabled:opacity-50',
              on ? 'border-primary bg-primary-soft/60' : 'border-line-strong bg-surface hover:bg-sunken',
            )}
          >
            <Icon className={cn('mt-0.5 h-4 w-4 shrink-0', on ? 'text-primary' : 'text-ink-3')} aria-hidden />
            <span className="min-w-0">
              <span className={cn('block text-[13.5px] font-medium', on ? 'text-primary' : 'text-ink')}>{title}</span>
              {!compact && <span className="mt-0.5 block text-[12.5px] text-ink-3">{body}</span>}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/** How a document's access reads in a list: everyone, its departments, or admins and HR only.
 *  `departments` is undefined while loading: a restricted document then reads as restricted. */
export function accessSummary(doc: Pick<CompanyDocument, 'restricted' | 'department_ids'>, departments: readonly Department[] | undefined): string {
  if (!doc.restricted) return t('Everyone');
  if (!departments) return t('Restricted');
  const names = departmentNames(doc.department_ids, departments);
  return names.length ? joinNames(names) : t('Admins and HR only');
}

export function DocumentAccessDialog({ doc, onClose }: { doc: CompanyDocument | null; onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const allowed = useHasFeature('department_documents') !== false;
  const departments = useDepartments(!!doc);
  const list = departments.data ?? [];
  const [restricted, setRestricted] = useState(false);
  const [ids, setIds] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!doc) return;
    setRestricted(doc.restricted);
    setIds(doc.department_ids);
    setError(null);
  }, [doc]);

  // Without the plan, the only change allowed is opening the document to everyone.
  const changed =
    !!doc && (restricted !== doc.restricted || (restricted && [...ids].sort().join() !== [...doc.department_ids].sort().join()));
  const canSave = changed && (allowed || !restricted);

  async function save() {
    if (!doc) return;
    setBusy(true);
    setError(null);
    try {
      await documentsApi.setAccess(doc.document_id, { restricted, department_ids: restricted ? ids : [] });
      for (const queryKey of [qk.documents, qk.departments]) void qc.invalidateQueries({ queryKey });
      const names = departmentNames(ids, list);
      toast.success(
        'Access updated',
        !restricted
          ? t('Everyone in your company now gets answers from {file}.', { file: doc.filename })
          : names.length
            ? t('Only {departments}, admins and HR now get answers from {file}.', { departments: joinNames(names), file: doc.filename })
            : t('Only admins and HR now get answers from {file}.', { file: doc.filename }),
      );
      onClose();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={!!doc}
      onOpenChange={(o) => !o && onClose()}
      busy={busy}
      title={t('Who gets answers from this document?')}
      description={doc && <bdi>{doc.filename}</bdi>}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            {t('Cancel')}
          </Button>
          <Button onClick={() => void save()} loading={busy} disabled={!canSave}>
            {t('Save access')}
          </Button>
        </>
      }
    >
      <div className="space-y-4 pb-4">
        {error && <Alert tone="error">{error}</Alert>}
        {!allowed && (
          <Alert
            tone="info"
            title={t('Department documents are part of the Max plan')}
            action={
              <ButtonLink to="/settings/plan" size="sm" variant="secondary">
                {t('See plans')}
              </ButtonLink>
            }
          >
            {t('On your plan you can make this document visible to everyone again.')}
          </Alert>
        )}
        <AccessChoice restricted={restricted} onChange={setRestricted} restrictDisabled={!allowed} />
        {restricted && (
          <DepartmentPicker
            label={t('Departments')}
            departments={list}
            value={ids}
            onChange={setIds}
            disabled={!allowed}
            empty={t('No departments yet. Add them from the People page.')}
            hint={ids.length ? undefined : t('With no department chosen, only admins and HR get answers from it.')}
          />
        )}
        <p className="text-[12.5px] text-ink-3">
          {t('Admins and HR always get answers from every document. Changes apply to the next question asked.')}
        </p>
      </div>
    </Dialog>
  );
}
