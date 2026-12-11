import { t, tn, tNodes } from '@/lib/i18n';
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent, type FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Archive, ArchiveRestore, CheckCircle2, Copy, FileText, FileUp, Loader2, RefreshCw, Search, Trash2, UploadCloud, XCircle } from 'lucide-react';
import { cn } from '@/lib/cn';
import { useCurrentUser } from '@/lib/auth/AuthProvider';
import { documentsApi } from '@/lib/api/services';
import { ApiError, errorMessage } from '@/lib/api/client';
import type { DuplicateUploadDetail } from '@/lib/api/types';
import { uploadLog, type LoggedDocument } from '@/lib/storage';
import { qk } from '@/lib/queries';
import { fileExtension, formatBytes, formatDate, formatNumber, formatRelative } from '@/lib/format';
import { PageHeader } from '@/components/layout/PageHeader';
import { StorageCard } from '@/components/StorageCard';
import { Card, CardHeader } from '@/components/ui/Card';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Alert, EmptyState } from '@/components/ui/Feedback';
import { Field, Input } from '@/components/ui/Field';
import { ConfirmDialog } from '@/components/ui/Dialog';
import { Pagination, Table, Td, Th, THead, Tr } from '@/components/ui/Table';
import { useToast } from '@/components/ui/Toast';

const ACCEPTED = ['pdf', 'docx', 'pptx', 'xlsx', 'html', 'htm', 'md'];
const MAX_BYTES = 50 * 1024 * 1024;
const PAGE_SIZE = 8;

// 'conflict': a document with this file name exists; the admin may replace it (see POST /upload).
type Phase = 'queued' | 'uploading' | 'processing' | 'done' | 'error' | 'conflict';
interface QueueItem {
  key: string;
  file: File;
  phase: Phase;
  progress: number;
  error?: string;
  chunks?: number;
  replace?: boolean;
  version?: number;
  existing?: DuplicateUploadDetail['existing'];
}

/** The duplicate-upload refusal in an error from POST /upload, if that is what it is. */
function duplicateDetail(err: unknown): DuplicateUploadDetail | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const detail = (err.body as { detail?: unknown } | undefined)?.detail as DuplicateUploadDetail | undefined;
  return detail && typeof detail === 'object' && 'code' in detail ? detail : null;
}

/** The server's duplicate refusal, in the user's language (the server's text has the file name in it). */
function duplicateMessage(d: DuplicateUploadDetail): string {
  if (d.code === 'filename_exists') {
    return t('A document named “{name}” already exists (version {version}). Replace it to make this file its new version.', {
      name: d.existing.filename,
      version: d.existing.version,
    });
  }
  return d.existing.status === 'archived'
    ? t('This file is already uploaded as the archived document “{name}”. Restore it instead of uploading it again.', { name: d.existing.filename })
    : t('This file is already uploaded as “{name}”.', { name: d.existing.filename });
}

function validate(file: File): string | null {
  if (!ACCEPTED.includes(fileExtension(file.name)))
    return t('Unsupported file type. Use {types}.', { types: ACCEPTED.filter((e) => e !== 'htm').map((e) => e.toUpperCase()).join(', ') });
  if (file.size === 0) return t('This file is empty.');
  if (file.size > MAX_BYTES) return t('This file is {size}. The limit is 50 MB.', { size: formatBytes(file.size) });
  return null;
}

function FileBadge({ name }: { name: string }) {
  const ext = fileExtension(name) || 'file';
  return (
    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-line bg-sunken font-mono text-[9.5px] font-medium uppercase text-ink-2">
      {ext.slice(0, 4)}
    </span>
  );
}

function UploadRow({ item, onDismiss, onReplace }: { item: QueueItem; onDismiss: () => void; onReplace: () => void }) {
  const label =
    item.phase === 'queued'
      ? t('Waiting…')
      : item.phase === 'uploading'
        ? t('Uploading {percent}%', { percent: Math.round(item.progress * 100) })
        : item.phase === 'processing'
          ? t('Reading, chunking and indexing…')
          : item.phase === 'done'
            ? item.replace && item.version
              ? tn(item.chunks ?? 0, 'Replaced as version {version} · {n} chunk', 'Replaced as version {version} · {n} chunks', { version: item.version })
              : tn(item.chunks ?? 0, 'Indexed · {n} chunk', 'Indexed · {n} chunks')
            : item.error;
  return (
    <li className="flex items-center gap-3 py-3">
      <FileBadge name={item.file.name} />
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-3">
          <p className="truncate text-[14px] font-medium text-ink">{item.file.name}</p>
          <span className="shrink-0 font-mono text-2xs text-ink-3">{formatBytes(item.file.size)}</span>
        </div>
        <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-ink/[0.07]" aria-hidden>
          <div
            className={cn(
              'h-full rounded-full transition-[width] duration-300',
              item.phase === 'error' ? 'bg-danger' : item.phase === 'conflict' ? 'bg-warn' : item.phase === 'done' ? 'bg-accent' : 'bg-primary',
              item.phase === 'processing' && 'animate-pulse',
            )}
            style={{ width: `${item.phase === 'queued' || item.phase === 'conflict' ? 0 : item.phase === 'uploading' ? item.progress * 70 : item.phase === 'processing' ? 85 : 100}%` }}
          />
        </div>
        <p
          className={cn('mt-1 flex items-center gap-1.5 text-[12.5px]', item.phase === 'error' ? 'text-danger' : item.phase === 'conflict' ? 'text-warn' : 'text-ink-3')}
          role={item.phase === 'error' || item.phase === 'conflict' ? 'alert' : undefined}
        >
          {item.phase === 'processing' || item.phase === 'uploading' ? (
            <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
          ) : item.phase === 'done' ? (
            <CheckCircle2 className="h-3 w-3 text-accent" aria-hidden />
          ) : item.phase === 'error' ? (
            <XCircle className="h-3 w-3" aria-hidden />
          ) : item.phase === 'conflict' ? (
            <AlertTriangle className="h-3 w-3" aria-hidden />
          ) : null}
          {label}
        </p>
      </div>
      {item.phase === 'conflict' && (
        <Button size="sm" variant="secondary" icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={onReplace}>
          {t('Replace')}
        </Button>
      )}
      {(item.phase === 'done' || item.phase === 'error' || item.phase === 'conflict') && (
        <button onClick={onDismiss} className="rounded p-1 text-ink-3 hover:bg-ink/5 hover:text-ink" aria-label={`Dismiss ${item.file.name}`}>
          <XCircle className="h-4 w-4" />
        </button>
      )}
    </li>
  );
}

type Action = { kind: 'archive' | 'unarchive' | 'delete'; doc: Pick<LoggedDocument, 'document_id' | 'filename'> };

export default function Documents() {
  const { user } = useCurrentUser();
  const toast = useToast();
  const qc = useQueryClient();
  const [docs, setDocs] = useState<LoggedDocument[]>(() => uploadLog.list(user.company_id));
  const [queue, setQueue] = useState<QueueItem[]>([]);
  const [dragging, setDragging] = useState(false);
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(0);
  const [action, setAction] = useState<Action | null>(null);
  const [busyAction, setBusyAction] = useState(false);
  const [manualId, setManualId] = useState('');
  const fileInput = useRef<HTMLInputElement>(null);
  const working = useRef(false);

  const saveDocs = useCallback(
    (fn: (d: LoggedDocument[]) => LoggedDocument[]) =>
      setDocs((prev) => {
        const next = fn(prev);
        uploadLog.save(user.company_id, next);
        return next;
      }),
    [user.company_id],
  );

  const patch = (key: string, p: Partial<QueueItem>) => setQueue((q) => q.map((i) => (i.key === key ? { ...i, ...p } : i)));

  // Uploads run one at a time: each request blocks while the server extracts and embeds the file.
  useEffect(() => {
    if (working.current) return;
    const next = queue.find((i) => i.phase === 'queued');
    if (!next) return;
    working.current = true;
    patch(next.key, { phase: 'uploading', progress: 0 });
    documentsApi
      .upload(next.file, (f) => patch(next.key, f >= 1 ? { phase: 'processing', progress: 1 } : { progress: f }), next.replace)
      .then((res) => {
        patch(next.key, { phase: 'done', chunks: res.total_chunks, version: res.version });
        const now = new Date().toISOString();
        // A replacement retires the old version, so it leaves this browser's list too.
        saveDocs((d) => [
          { document_id: res.document_id, filename: res.filename, total_chunks: res.total_chunks, uploaded_at: now, state: 'ready', state_changed_at: now },
          ...d.filter((x) => x.document_id !== res.document_id && x.document_id !== res.replaced_document_id),
        ]);
        void qc.invalidateQueries({ queryKey: qk.storage });
        if (res.replaced_document_id)
          toast.success(t('Document replaced (version {version})', { version: res.version }), t('{file} now answers from the new file.', { file: res.filename }));
        else toast.success('Document indexed', t('{file} is now available to the assistant.', { file: res.filename }));
      })
      .catch((err) => {
        const duplicate = duplicateDetail(err);
        if (duplicate?.code === 'filename_exists') {
          // Not an error: the row offers to replace the existing document.
          patch(next.key, { phase: 'conflict', error: duplicateMessage(duplicate), existing: duplicate.existing });
          return;
        }
        const message = duplicate ? duplicateMessage(duplicate) : errorMessage(err);
        patch(next.key, { phase: 'error', error: message });
        toast.error(duplicate ? t('Already uploaded') : t('Couldn’t upload {file}', { file: next.file.name }), message);
      })
      .finally(() => {
        working.current = false;
        setQueue((q) => [...q]);
      });
  }, [queue, qc, saveDocs, toast]);

  function addFiles(list: FileList | null) {
    if (!list?.length) return;
    const items: QueueItem[] = Array.from(list).map((file) => {
      const problem = validate(file);
      return { key: `${file.name}-${file.size}-${file.lastModified}-${Math.random()}`, file, phase: problem ? 'error' : 'queued', progress: 0, error: problem ?? undefined };
    });
    setQueue((q) => [...q, ...items]);
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragging(false);
    addFiles(e.dataTransfer.files);
  }

  async function runAction() {
    if (!action) return;
    const { kind, doc } = action;
    setBusyAction(true);
    try {
      const fn = kind === 'archive' ? documentsApi.archive : kind === 'unarchive' ? documentsApi.unarchive : documentsApi.remove;
      const res = await fn(doc.document_id);
      const now = new Date().toISOString();
      if (kind === 'delete') saveDocs((d) => d.filter((x) => x.document_id !== doc.document_id));
      else saveDocs((d) => d.map((x) => (x.document_id === doc.document_id ? { ...x, state: kind === 'archive' ? 'archived' : 'ready', state_changed_at: now } : x)));
      if (kind === 'delete') void qc.invalidateQueries({ queryKey: qk.storage });
      toast.success(res.message || 'Done', doc.filename);
      setAction(null);
      setManualId('');
    } catch (err) {
      toast.error(kind === 'delete' ? t('Couldn’t delete document') : kind === 'archive' ? t('Couldn’t archive document') : t('Couldn’t restore document'), errorMessage(err));
    } finally {
      setBusyAction(false);
    }
  }

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? docs.filter((d) => d.filename.toLowerCase().includes(q) || d.document_id.includes(q)) : docs;
  }, [docs, query]);
  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const rows = filtered.slice(safePage * PAGE_SIZE, safePage * PAGE_SIZE + PAGE_SIZE);
  const activeUploads = queue.some((i) => i.phase === 'uploading' || i.phase === 'processing' || i.phase === 'queued');

  function submitManual(e: FormEvent, kind: Action['kind']) {
    e.preventDefault();
    const id = manualId.trim();
    if (!id) return;
    const known = docs.find((d) => d.document_id === id);
    setAction({ kind, doc: { document_id: id, filename: known?.filename ?? t('Document {id}…', { id: id.slice(0, 8) }) } });
  }

  const copy = async (id: string) => {
    try {
      await navigator.clipboard.writeText(id);
      toast.info('Document ID copied');
    } catch {
      /* blocked */
    }
  };

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        eyebrow={t('Manage')}
        title={t('Documents')}
        description={t('Upload the handbooks, policies and guides your assistant answers from. Each file is read, split into passages and indexed for your company only.')}
        actions={
          <Button icon={<FileUp className="h-4 w-4" />} onClick={() => fileInput.current?.click()}>
            {t('Upload documents')}
          </Button>
        }
      />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
        <Card>
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={onDrop}
            className={cn(
              'm-2 flex flex-col items-center rounded-lg border-2 border-dashed px-6 py-10 text-center transition-colors',
              dragging ? 'border-primary bg-primary-soft/50' : 'border-line-strong bg-sunken/50',
            )}
          >
            <span className="flex h-11 w-11 items-center justify-center rounded-full bg-surface text-primary shadow-card">
              <UploadCloud className="h-5 w-5" aria-hidden />
            </span>
            <p className="mt-4 font-medium text-ink">{t('Drag files here, or browse')}</p>
            <p className="mt-1 text-[13px] text-ink-3">{t('PDF, DOCX, PPTX, XLSX, HTML or Markdown · up to 50 MB each')}</p>
            <Button variant="secondary" size="sm" className="mt-4" onClick={() => fileInput.current?.click()}>
              {t('Choose files')}
            </Button>
            <input
              ref={fileInput}
              type="file"
              multiple
              accept={ACCEPTED.map((e) => `.${e}`).join(',')}
              className="sr-only"
              tabIndex={-1}
              onChange={(e) => {
                addFiles(e.target.files);
                e.target.value = '';
              }}
            />
          </div>
          {queue.length > 0 && (
            <div className="border-t border-line px-5">
              <div className="flex items-center justify-between pt-3">
                <p className="eyebrow">{t('Upload queue')}</p>
                {!activeUploads && (
                  <button className="text-[12.5px] text-ink-3 hover:text-ink" onClick={() => setQueue([])}>
                    {t('Clear')}
                  </button>
                )}
              </div>
              <ul className="divide-y divide-line">
                {queue.map((i) => (
                  <UploadRow
                    key={i.key}
                    item={i}
                    onDismiss={() => setQueue((q) => q.filter((x) => x.key !== i.key))}
                    onReplace={() => patch(i.key, { phase: 'queued', progress: 0, error: undefined, replace: true })}
                  />
                ))}
              </ul>
              {activeUploads && <p className="pb-3 text-[12.5px] text-ink-3">{t('Indexing can take a minute for long documents. Keep this tab open until it finishes.')}</p>}
            </div>
          )}
        </Card>

        <StorageCard className="h-fit" />
      </div>

      <Card className="mt-6">
        <CardHeader
          eyebrow={t('Upload log')}
          title={t('Documents uploaded from this browser')}
          description={t('Leadger’s API doesn’t list a company’s documents yet, so this log keeps the documents you upload here, with the status of your last action.')}
          actions={
            docs.length > 0 && (
              <div className="relative">
                <Search className="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-3" aria-hidden />
                <Input
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    setPage(0);
                  }}
                  placeholder={t('Search by name or ID')}
                  aria-label={t('Search documents')}
                  className="h-9 w-56 ps-9"
                />
              </div>
            )
          }
        />
        <div className="mt-4">
          {docs.length === 0 ? (
            <EmptyState
              icon={FileText}
              title={t('No uploads from this browser yet')}
              description={t('Documents you upload here will appear in this list so you can archive or delete them later.')}
              action={
                <Button variant="secondary" icon={<FileUp className="h-4 w-4" />} onClick={() => fileInput.current?.click()}>
                  {t('Upload a document')}
                </Button>
              }
            />
          ) : filtered.length === 0 ? (
            <EmptyState icon={Search} title={t('No matching documents')} description={t('Nothing matches “{query}”.', { query })} />
          ) : (
            <>
              <Table>
                <THead>
                  <tr>
                    <Th>{t('Document')}</Th>
                    <Th className="hidden md:table-cell">{t('Uploaded')}</Th>
                    <Th className="hidden sm:table-cell text-end">{t('Chunks')}</Th>
                    <Th>{t('Status')}</Th>
                    <Th className="text-end">
                      <span className="sr-only">{t('Actions')}</span>
                    </Th>
                  </tr>
                </THead>
                <tbody>
                  {rows.map((d) => (
                    <Tr key={d.document_id}>
                      <Td>
                        <div className="flex items-center gap-3">
                          <FileBadge name={d.filename} />
                          <div className="min-w-0">
                            <p className="max-w-[260px] truncate font-medium text-ink" title={d.filename}>
                              {d.filename}
                            </p>
                            <button onClick={() => void copy(d.document_id)} className="group inline-flex items-center gap-1 font-mono text-2xs text-ink-3 hover:text-ink" title={t('Copy document ID')}>
                              {d.document_id.slice(0, 8)}…
                              <Copy className="h-3 w-3 opacity-0 group-hover:opacity-100" aria-hidden />
                            </button>
                          </div>
                        </div>
                      </Td>
                      <Td className="hidden whitespace-nowrap md:table-cell">{formatDate(d.uploaded_at)}</Td>
                      <Td className="hidden text-end tabular sm:table-cell">{formatNumber(d.total_chunks)}</Td>
                      <Td>
                        <span title={t('Last changed {when}', { when: formatRelative(d.state_changed_at) })}>
                          {d.state === 'ready' ? <Badge tone="accent" dot>{t('Ready')}</Badge> : <Badge tone="neutral" dot>{t('Archived')}</Badge>}
                        </span>
                      </Td>
                      <Td className="text-end">
                        <div className="flex justify-end gap-1">
                          {d.state === 'ready' ? (
                            <Button variant="ghost" size="sm" icon={<Archive className="h-3.5 w-3.5" />} onClick={() => setAction({ kind: 'archive', doc: d })}>
                              <span className="hidden lg:inline">{t('Archive')}</span>
                            </Button>
                          ) : (
                            <Button variant="ghost" size="sm" icon={<ArchiveRestore className="h-3.5 w-3.5" />} onClick={() => setAction({ kind: 'unarchive', doc: d })}>
                              <span className="hidden lg:inline">{t('Restore')}</span>
                            </Button>
                          )}
                          <Button variant="danger-ghost" size="sm" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setAction({ kind: 'delete', doc: d })} aria-label={`Delete ${d.filename}`}>
                            <span className="hidden lg:inline">{t('Delete')}</span>
                          </Button>
                        </div>
                      </Td>
                    </Tr>
                  ))}
                </tbody>
              </Table>
              <Pagination page={safePage} pageCount={pageCount} total={filtered.length} pageSize={PAGE_SIZE} onPage={setPage} noun={t('documents')} />
            </>
          )}
        </div>
      </Card>

      <Card className="mt-6">
        <CardHeader
          eyebrow={t('By document ID')}
          title={t('Manage a document uploaded elsewhere')}
          description={t('Uploaded from another browser or by another admin? Paste its document ID to archive, restore or delete it.')}
        />
        <form className="flex flex-col gap-3 px-5 pb-5 pt-4 sm:flex-row sm:items-end" onSubmit={(e) => submitManual(e, 'archive')}>
          <Field label={t('Document ID')} className="flex-1">
            {(p) => <Input {...p} value={manualId} onChange={(e) => setManualId(e.target.value)} placeholder={t('e.g. 7fc638cd-2ec1-4a83-9ef1-db4dfed2747b')} className="font-mono text-[13px]" spellCheck={false} />}
          </Field>
          <div className="flex gap-2">
            <Button type="submit" variant="secondary" disabled={!manualId.trim()} icon={<Archive className="h-4 w-4" />}>
              {t('Archive')}
            </Button>
            <Button variant="secondary" disabled={!manualId.trim()} icon={<ArchiveRestore className="h-4 w-4" />} onClick={(e) => submitManual(e, 'unarchive')}>
              {t('Restore')}
            </Button>
            <Button variant="danger-ghost" disabled={!manualId.trim()} icon={<Trash2 className="h-4 w-4" />} onClick={(e) => submitManual(e, 'delete')}>
              {t('Delete')}
            </Button>
          </div>
        </form>
      </Card>

      <Alert tone="info" className="mt-6" title={t('About archiving')}>
        {t('Archiving marks a document as archived in your knowledge base and can be undone at any time. The assistant’s search does not yet exclude archived documents, so delete a document if it must stop informing answers.')}
      </Alert>

      <ConfirmDialog
        open={!!action}
        onOpenChange={(o) => !o && setAction(null)}
        busy={busyAction}
        tone={action?.kind === 'delete' ? 'danger' : 'primary'}
        title={action?.kind === 'delete' ? t('Delete this document?') : action?.kind === 'archive' ? t('Archive this document?') : t('Restore this document?')}
        description={
          action?.kind === 'delete' ? (
            <>
              {tNodes('{file} and all of its indexed passages will be permanently removed. This can’t be undone.', { file: <strong className="font-medium text-ink">{action.doc.filename}</strong> })}
            </>
          ) : action?.kind === 'archive' ? (
            <>
              {tNodes('{file} will be marked as archived. You can restore it later.', { file: <strong className="font-medium text-ink">{action?.doc.filename}</strong> })}
            </>
          ) : (
            <>
              {tNodes('{file} will be marked as ready again.', { file: <strong className="font-medium text-ink">{action?.doc.filename}</strong> })}
            </>
          )
        }
        confirmLabel={action?.kind === 'delete' ? t('Delete document') : action?.kind === 'archive' ? t('Archive') : t('Restore')}
        onConfirm={() => void runAction()}
      />
    </div>
  );
}
