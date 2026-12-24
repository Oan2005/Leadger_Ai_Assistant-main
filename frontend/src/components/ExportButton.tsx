import { t } from '@/lib/i18n';
import { useState } from 'react';
import { Download, Lock } from 'lucide-react';
import { errorMessage } from '@/lib/api/client';
import { exportsApi, type ExportKind } from '@/lib/api/services';
import { useHasFeature } from '@/lib/queries';
import { Button } from '@/components/ui/Button';
import { useToast } from '@/components/ui/Toast';

/** Downloads a CSV export. On plans without exports it shows a lock and explains instead. */
export function ExportButton({
  kind,
  query,
  label,
}: {
  kind: ExportKind;
  query?: Parameters<typeof exportsApi.csv>[1];
  label?: string;
}) {
  const included = useHasFeature('exports');
  const toast = useToast();
  const [busy, setBusy] = useState(false);

  async function run() {
    if (included === false) {
      toast.info('Exports are part of the Pro and Max plans', 'See Plan & usage, or ask your administrator.');
      return;
    }
    setBusy(true);
    try {
      await exportsApi.csv(kind, query);
    } catch (err) {
      toast.error('Couldn’t export', errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Button
      variant="secondary"
      loading={busy}
      icon={included === false ? <Lock className="h-4 w-4" /> : <Download className="h-4 w-4" />}
      onClick={() => void run()}
    >
      {label ?? t('Export CSV')}
    </Button>
  );
}
