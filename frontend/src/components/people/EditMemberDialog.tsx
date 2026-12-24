import { t } from '@/lib/i18n';
import { PhoneInput, phoneNumberError } from '@/components/ui/PhoneInput';
import { useEffect, useState, type FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { peopleApi } from '@/lib/api/services';
import { errorMessage } from '@/lib/api/client';
import type { CompanyMember, Department, KnownRole } from '@/lib/api/types';
import { INVITABLE_ROLES, normalizeRole, roleDescription, roleLabel } from '@/lib/roles';
import { qk } from '@/lib/queries';
import { hasErrors, required, type Errors } from '@/lib/validation';
import { Dialog } from '@/components/ui/Dialog';
import { Button } from '@/components/ui/Button';
import { Field, Input, Select } from '@/components/ui/Field';
import { Alert } from '@/components/ui/Feedback';
import { useToast } from '@/components/ui/Toast';
import { DepartmentPicker } from '@/components/departments/DepartmentPicker';

const sameIds = (a: readonly string[], b: readonly string[]) => [...a].sort().join() === [...b].sort().join();

export function EditMemberDialog({
  member,
  isSelf,
  departments,
  departmentsAllowed,
  onClose,
}: {
  member: CompanyMember | null;
  isSelf: boolean;
  /** The company's departments; the picker shows when there are any and the member's are known. */
  departments: readonly Department[];
  /** The plan includes department documents (Max): otherwise the departments are shown but locked. */
  departmentsAllowed: boolean;
  onClose: () => void;
}) {
  const toast = useToast();
  const qc = useQueryClient();
  const [name, setName] = useState('');
  const [phone, setPhone] = useState('');
  const [role, setRole] = useState<KnownRole>('employee');
  const [departmentIds, setDepartmentIds] = useState<string[]>([]);
  const [errors, setErrors] = useState<Errors<'name' | 'phone'>>({});
  const [serverError, setServerError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const roleLocked = isSelf || !!member?.is_owner;
  const showDepartments = departments.length > 0 && member?.department_ids != null;

  useEffect(() => {
    if (!member) return;
    setName(member.full_name);
    setPhone(member.phone ?? '');
    setRole(normalizeRole(member.role));
    setDepartmentIds(member.department_ids ?? []);
    setErrors({});
    setServerError(null);
  }, [member]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!member) return;
    const next = { name: required(name, /* i18n */ 'a name'), phone: phone.trim() ? phoneNumberError(phone) : undefined };
    setErrors(next);
    if (hasErrors(next)) return;

    const body: { full_name?: string; phone?: string; role?: KnownRole } = {};
    if (name.trim() !== member.full_name) body.full_name = name.trim();
    if (phone.trim() !== (member.phone ?? '')) body.phone = phone.trim();
    if (!roleLocked && role !== normalizeRole(member.role)) body.role = role;
    const departmentsChanged = showDepartments && departmentsAllowed && !sameIds(departmentIds, member.department_ids ?? []);
    if (!Object.keys(body).length && !departmentsChanged) return onClose();

    setBusy(true);
    setServerError(null);
    try {
      if (Object.keys(body).length) await peopleApi.update(member.user_id, body);
      if (departmentsChanged) {
        await peopleApi.setDepartments(member.user_id, departmentIds);
        void qc.invalidateQueries({ queryKey: qk.departments });
      }
      await qc.invalidateQueries({ queryKey: qk.people });
      if (isSelf) await qc.invalidateQueries({ queryKey: ['me'] });
      toast.success('Changes saved', t('{name}’s details were updated.', { name: name.trim() }));
      onClose();
    } catch (err) {
      setServerError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={!!member}
      onOpenChange={(o) => !o && onClose()}
      busy={busy}
      title={t('Edit member')}
      description={member?.email}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            {t('Cancel')}
          </Button>
          <Button type="submit" form="edit-member" loading={busy}>
            {t('Save changes')}
          </Button>
        </>
      }
    >
      <form id="edit-member" onSubmit={onSubmit} noValidate className="space-y-4 pb-4">
        {serverError && <Alert tone="error">{serverError}</Alert>}
        <Field label={t('Full name')} error={errors.name}>
          {(p) => <Input {...p} value={name} onChange={(e) => setName(e.target.value)} />}
        </Field>
        <Field label={t('Phone')} error={errors.phone} optional>
          {(p) => <PhoneInput {...p} value={phone} onChange={setPhone} />}
        </Field>
        <Field label={t('Role')} hint={
            member?.is_owner
              ? t('The person who registered the company stays an administrator.')
              : isSelf
                ? t('You can’t change your own role. Ask another administrator.')
                : roleDescription(role)
          }>
          {(p) => (
            <Select {...p} value={role} onChange={(e) => setRole(e.target.value as KnownRole)} disabled={roleLocked}>
              {INVITABLE_ROLES.map((r) => (
                <option key={r} value={r}>
                  {roleLabel(r)}
                </option>
              ))}
            </Select>
          )}
        </Field>
        {showDepartments && (
          <DepartmentPicker
            label={t('Departments')}
            departments={departments}
            value={departmentIds}
            onChange={setDepartmentIds}
            disabled={!departmentsAllowed}
            hint={
              !departmentsAllowed
                ? t('Changing departments is part of the Max plan.')
                : role === 'employee'
                  ? t('They get answers from documents for everyone, and from those restricted to their departments.')
                  : t('Admins and HR get answers from every document, whatever their departments.')
            }
          />
        )}
      </form>
    </Dialog>
  );
}
