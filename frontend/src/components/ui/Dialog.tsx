import { t } from '@/lib/i18n';
import { useState, type ReactNode } from 'react';
import * as D from '@radix-ui/react-dialog';
import { X } from 'lucide-react';
import { cn } from '@/lib/cn';
import { Button } from './Button';
import { Field, Input } from './Field';

interface DialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  size?: 'sm' | 'md' | 'lg';
  /** Prevents closing while a request is in flight. */
  busy?: boolean;
}

export function Dialog({ open, onOpenChange, title, description, children, footer, size = 'md', busy }: DialogProps) {
  return (
    <D.Root open={open} onOpenChange={(o) => !busy && onOpenChange(o)}>
      <D.Portal>
        <D.Overlay className="fixed inset-0 z-50 bg-ink/30 backdrop-blur-[2px] data-[state=open]:animate-fade-in" />
        <D.Content
          className={cn(
            'fixed left-1/2 top-1/2 z-50 max-h-[calc(100dvh-32px)] w-[calc(100vw-32px)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-xl border border-line bg-surface shadow-pop focus:outline-none data-[state=open]:animate-fade-in',
            size === 'sm' ? 'max-w-[420px]' : size === 'lg' ? 'max-w-[720px]' : 'max-w-[520px]',
          )}
          onEscapeKeyDown={(e) => busy && e.preventDefault()}
          onPointerDownOutside={(e) => busy && e.preventDefault()}
        >
          <div className="flex items-start justify-between gap-4 px-6 pt-5">
            <div className="min-w-0">
              <D.Title className="font-serif text-[19px] break-words font-medium text-ink">{title}</D.Title>
              {description ? (
                <D.Description className="mt-1 text-[13.5px] text-ink-3">{description}</D.Description>
              ) : (
                <D.Description className="sr-only">{title}</D.Description>
              )}
            </div>
            <D.Close asChild disabled={busy}>
              <Button variant="ghost" size="icon" className="-me-2 -mt-1 h-8 w-8" aria-label={t('Close')}>
                <X className="h-4 w-4" />
              </Button>
            </D.Close>
          </div>
          {children && <div className="px-6 pb-2 pt-4">{children}</div>}
          {footer && <div className="flex flex-wrap justify-end gap-2 border-t border-line bg-sunken/70 px-6 py-3.5">{footer}</div>}
        </D.Content>
      </D.Portal>
    </D.Root>
  );
}

interface ConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: ReactNode;
  confirmLabel: string;
  onConfirm: () => void;
  busy?: boolean;
  tone?: 'danger' | 'primary';
  /** When set, the user must type this exact text to enable the confirm button. */
  confirmText?: string;
}

export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel,
  onConfirm,
  busy,
  tone = 'danger',
  confirmText,
}: ConfirmDialogProps) {
  const [typed, setTyped] = useState('');
  const locked = confirmText !== undefined && typed.trim() !== confirmText;
  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o) setTyped('');
        onOpenChange(o);
      }}
      title={title}
      description={description}
      size="sm"
      busy={busy}
      footer={
        <>
          <Button variant="secondary" onClick={() => onOpenChange(false)} disabled={busy}>
            {t('Cancel')}
          </Button>
          <Button variant={tone === 'danger' ? 'danger' : 'primary'} onClick={onConfirm} loading={busy} disabled={locked}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      {confirmText !== undefined && (
        <Field label={`Type “${confirmText}” to confirm`}>
          {(p) => <Input {...p} value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" spellCheck={false} />}
        </Field>
      )}
    </Dialog>
  );
}
