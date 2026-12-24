import { t } from '@/lib/i18n';
import type { ReactNode } from 'react';
import { Check } from 'lucide-react';
import { cn } from '@/lib/cn';
import type { Department } from '@/lib/api/types';

/** The names of `ids`, in the departments' order (by name). Ids of deleted departments are skipped. */
export function departmentNames(ids: readonly string[] | null | undefined, departments: readonly Department[]): string[] {
  if (!ids?.length) return [];
  const wanted = new Set(ids);
  return departments.filter((d) => wanted.has(d.department_id)).map((d) => d.name);
}

/** Toggle chips for choosing departments, under a legend. */
export function DepartmentPicker({
  label,
  hint,
  departments,
  value,
  onChange,
  disabled,
  empty,
}: {
  label: string;
  hint?: ReactNode;
  departments: readonly Department[];
  value: readonly string[];
  onChange: (ids: string[]) => void;
  disabled?: boolean;
  /** Shown instead of the chips when the company has no departments. */
  empty?: ReactNode;
}) {
  const toggle = (id: string) => onChange(value.includes(id) ? value.filter((x) => x !== id) : [...value, id]);
  return (
    <fieldset className="space-y-1.5" disabled={disabled}>
      <legend className="mb-1.5 text-[13px] font-medium text-ink">{label}</legend>
      {departments.length === 0 ? (
        <p className="text-[13px] text-ink-3">{empty ?? t('No departments yet.')}</p>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {departments.map((d) => {
            const on = value.includes(d.department_id);
            return (
              <button
                key={d.department_id}
                type="button"
                aria-pressed={on}
                onClick={() => toggle(d.department_id)}
                className={cn(
                  'inline-flex h-8 max-w-full items-center gap-1.5 rounded-full border px-3 text-[13px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-primary/15 disabled:cursor-not-allowed disabled:opacity-60',
                  on ? 'border-primary bg-primary-soft text-primary' : 'border-line-strong bg-surface text-ink-2 hover:bg-sunken',
                )}
              >
                {on && <Check className="h-3.5 w-3.5 shrink-0" aria-hidden />}
                <bdi className="truncate">{d.name}</bdi>
              </button>
            );
          })}
        </div>
      )}
      {hint && <p className="text-[12.5px] text-ink-3">{hint}</p>}
    </fieldset>
  );
}
