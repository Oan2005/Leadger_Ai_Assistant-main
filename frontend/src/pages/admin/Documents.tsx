import { t, tn, tNodes } from '@/lib/i18n';
import { useEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Archive, ArchiveRestore, CheckCircle2, FileText, FileUp, Globe, Loader2, Lock, RefreshCw, Search, Trash2, UploadCloud, XCircle } from 'lucide-react';
import { cn } from '@/lib/cn';
import { useCurrentUser } from '@/lib/auth/AuthProvider';
import { documentsApi } from '@/lib/api/services';
import { ApiError, errorMessage } from '@/lib/api/client';
import type { CompanyDocument, Department, DocumentAccess, DuplicateUploadDetail } from '@/lib/api/types';
import { qk, useDepartments, useDocuments, useHasFeature } from '@/lib/queries';
import { fileExtension, formatBytes, formatDate, formatNumber, humanize } from '@/lib/format';
import { PageHeader } from '@/components/layout/PageHeader';
import { StorageCard } from '@/components/StorageCard';
import { DocumentTextDialog } from '@/components/DocumentTextDialog';
import { DocumentReviewDialog, ReviewDateCell, reviewStage } from '@/components/DocumentReview';
import { AccessChoice, DocumentAccessDialog, accessSummary } from '@/components/departments/DocumentAccessDialog';
import { DepartmentPicker } from '@/components/departments/DepartmentPicker';
import { Card, CardHeader } from '@/components/ui/Card';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Alert, EmptyState, ErrorState, Skeleton } from '@/components/ui/Feedback';
import { Input } from '@/components/ui/Field';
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
  /** Pages read from pictures: the row warns about them until it is dismissed. */
  scannedPages?: number;
  replace?: boolean;
  version?: number;
  existing?: DuplicateUploadDetail['existing'];
  /** Set when the upload is restricted to departments from the start (Max plan). */
  access?: DocumentAccess;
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
        {item.phase === 'done' && !!item.scannedPages && (
          <div className="mt-2 flex items-start gap-2 rounded-md border border-warn/30 bg-warn-soft px-3 py-2 text-[12.5px] text-ink-2" role="alert">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn" aria-hidden />
            <p>
              <span className="font-medium text-ink">
                {tn(item.scannedPages, '{n} page is a scan.', '{n} pages are scans.')}
              </span>{' '}
              {t('Numbers and text on scanned pages can be read wrong or missed, and the assistant would repeat the mistake. If you have the original Word file or a PDF with selectable text, upload that and delete this one.')}
            </p>
          </div>
        )}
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

/** Who gets answers from a document; a button to change it when `onEdit` is given. */
function AccessCell({ doc, departments, onEdit }: { doc: CompanyDocument; departments: readonly Department[] | undefined; onEdit?: () => void }) {
  const label = accessSummary(doc, departments);
  const content = (
    <span className="inline-flex max-w-[190px] items-center gap-1.5">
      {doc.restricted ? <Lock className="h-3.5 w-3.5 shrink-0 text-warn" aria-hidden /> : <Globe className="h-3.5 w-3.5 shrink-0 text-ink-3" aria-hidden />}
      <bdi className="truncate">{label}</bdi>
    </span>
  );
  if (!onEdit) return <span className="text-[13px] text-ink-2">{content}</span>;
  return (
    <button type="button" onClick={onEdit} title={label} className="-mx-1.5 rounded-md px-1.5 py-1 text-[13px] text-ink-2 hover:bg-ink/5 hover:text-ink">
      {content}
      <span className="sr-only"> · {t('Change who gets answers from {file}', { file: doc.filename })}</span>
    </button>
  );
}

type Action = { kind: 'archive' | 'unarchive' | 'delete'; doc: Pick<CompanyDocument, 'document_id' | 'filename'> };

/** Admins manage the documents here. HR sees the same list and can read any document, nothing more. */
export default function Documents() {
  const canManage = useCurrentUser().role === 'admin';
  const toast = useToast();
  const qc = useQueryClient();
  const documents = useDocuments();
  const docs = useMemo(() => documents.data ?? [], [documents.data]);
  const [queue, setQueue] = useState<QueueItem[]>([]);
  const [dragging, setDragging] = useState(false);
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(0);
  const [action, setAction] = useState<Action | null>(null);
  const [busyAction, setBusyAction] = useState(false);
  const [reviewing, setReviewing] = useState<CompanyDocument | null>(null);
  // Review dates and their reminders come with the Pro and Max plans.
  const reviews = useHasFeature('review_reminders') === true && canManage;
  // Department documents (Max). Restrictions made before a downgrade still show, and can be lifted.
  const departmentsFeature = useHasFeature('department_documents');
  const anyRestricted = docs.some((d) => d.restricted);
  const showAccess = departmentsFeature === true || anyRestricted;
  const departments = useDepartments(showAccess && canManage);
  const departmentList = departments.data ?? [];
  // The access column makes the table wider: the action buttons keep their labels on wide screens only.
  const actionLabel = showAccess ? 'hidden 2xl:inline' : 'hidden lg:inline';
  const [uploadAccess, setUploadAccess] = useState<DocumentAccess>({ restricted: false, department_ids: [] });
  const [reading, setReading] = useState<CompanyDocument | null>(null);
  const [accessDoc, setAccessDoc] = useState<CompanyDocument | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const working = useRef(false);

  const patch = (key: string, p: Partial<QueueItem>) => setQueue((q) => q.map((i) => (i.key === key ? { ...i, ...p } : i)));
  // Uploads and actions change the list, the storage used and the plan usage page.
  const refresh = () => {
    for (const queryKey of [qk.documents, qk.storage, qk.usage]) void qc.invalidateQueries({ queryKey });
  };

  // Uploads run one at a time: each request blocks while the server extracts and embeds the file.
  useEffect(() => {
    if (working.current) return;
    const next = queue.find((i) => i.phase === 'queued');
    if (!next) return;
    working.current = true;
    patch(next.key, { phase: 'uploading', progress: 0 });
    documentsApi
      .upload(next.file, (f) => patch(next.key, f >= 1 ? { phase: 'processing', progress: 1 } : { progress: f }), next.replace, next.access)
      .then((res) => {
        patch(next.key, { phase: 'done', chunks: res.total_chunks, version: res.version, scannedPages: res.scanned_pages });
        refresh();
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
  }, [queue, qc, toast]);

  function addFiles(list: FileList | null) {
    if (!list?.length) return;
    // The access chosen when the files were added, so changing it later doesn't affect them.
    const access = departmentsFeature === true && uploadAccess.restricted ? { ...uploadAccess } : undefined;
    const items: QueueItem[] = Array.from(list).map((file) => {
      const problem = validate(file);
      return { key: `${file.name}-${file.size}-${file.lastModified}-${Math.random()}`, file, phase: problem ? 'error' : 'queued', progress: 0, error: problem ?? undefined, access };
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
      refresh();
      toast.success(res.message || 'Done', doc.filename);
      setAction(null);
    } catch (err) {
      toast.error(kind === 'delete' ? t('Couldn’t delete document') : kind === 'archive' ? t('Couldn’t archive document') : t('Couldn’t restore document'), errorMessage(err));
    } finally {
      setBusyAction(false);
    }
  }

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? docs.filter((d) => d.filename.toLowerCase().includes(q)) : docs;
  }, [docs, query]);
  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const rows = filtered.slice(safePage * PAGE_SIZE, safePage * PAGE_SIZE + PAGE_SIZE);
  const activeUploads = queue.some((i) => i.phase === 'uploading' || i.phase === 'processing' || i.phase === 'queued');
  const overdue = reviews ? docs.filter((d) => reviewStage(d) === 'overdue').length : 0;


  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        eyebrow={t('Manage')}
        title={t('Documents')}
        description={
          canManage
            ? t('Upload the handbooks, policies and guides your assistant answers from. Each file is read, split into passages and indexed for your company only.')
            : t('The handbooks, policies and guides your assistant answers from. Open one to read its text. Administrators add and remove documents.')
        }
        actions={
          canManage && (
            <Button icon={<FileUp className="h-4 w-4" />} onClick={() => fileInput.current?.click()}>
              {t('Upload documents')}
            </Button>
          )
        }
      />

      {canManage && (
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
            {departmentsFeature === true && (
              <div className="space-y-3 border-t border-line px-5 py-4">
                <p className="eyebrow">{t('Who gets answers from new uploads')}</p>
                <AccessChoice compact restricted={uploadAccess.restricted} onChange={(restricted) => setUploadAccess((a) => ({ ...a, restricted }))} />
                {uploadAccess.restricted && (
                  <DepartmentPicker
                    label={t('Departments')}
                    departments={departmentList}
                    value={uploadAccess.department_ids}
                    onChange={(department_ids) => setUploadAccess((a) => ({ ...a, department_ids }))}
                    empty={t('No departments yet. Add them from the People page.')}
                    hint={uploadAccess.department_ids.length ? undefined : t('With no department chosen, only admins and HR get answers from it.')}
                  />
                )}
                <p className="text-[12.5px] text-ink-3">
                  {t('A new version of a document keeps the access of the one it replaces, unless you limit it to departments here.')}
                </p>
              </div>
            )}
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
      )}

      <Card className={cn(canManage && 'mt-6')}>
        <CardHeader
          eyebrow={t('Knowledge base')}
          title={t('Your documents')}
          description={
            canManage
              ? t('Every document your company has uploaded. Open one to see the text the assistant reads. Archived documents no longer inform answers until you restore them.')
              : t('Every document your company has uploaded. Open one to see the text the assistant reads. Archived documents no longer inform answers.')
          }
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
                  placeholder={t('Search by name')}
                  aria-label={t('Search documents')}
                  className="h-9 w-56 ps-9"
                />
              </div>
            )
          }
        />
        {overdue > 0 && (
          <Alert tone="warn" className="mx-5 mt-4">
            {tn(overdue, '{n} document is past its review date. Check it’s still accurate, then mark it as reviewed.', '{n} documents are past their review date. Check they’re still accurate, then mark them as reviewed.')}
          </Alert>
        )}
        <div className="mt-4">
          {documents.isPending ? (
            <div className="space-y-3 px-5 pb-5">
              {[0, 1, 2].map((i) => (
                <Skeleton key={i} className="h-10 w-full" />
              ))}
            </div>
          ) : documents.isError ? (
            <ErrorState className="py-8" message={errorMessage(documents.error)} onRetry={() => void documents.refetch()} />
          ) : docs.length === 0 ? (
            <EmptyState
              icon={FileText}
              title={t('No documents yet')}
              description={canManage ? t('Upload your handbooks and policies so the assistant can answer from them.') : t('Documents appear here once an administrator uploads them.')}
              action={canManage && (
                <Button variant="secondary" icon={<FileUp className="h-4 w-4" />} onClick={() => fileInput.current?.click()}>
                  {t('Upload a document')}
                </Button>
              )}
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
                    {showAccess && <Th className="hidden md:table-cell">{t('Access')}</Th>}
                    {reviews && <Th className="hidden sm:table-cell">{t('Review by')}</Th>}
                    <Th className="hidden sm:table-cell text-end">{t('Chunks')}</Th>
                    <Th>{t('Status')}</Th>
                    {canManage && (
                      <Th className="text-end">
                        <span className="sr-only">{t('Actions')}</span>
                      </Th>
                    )}
                  </tr>
                </THead>
                <tbody>
                  {rows.map((d) => (
                    <Tr key={d.document_id}>
                      <Td>
                        <div className="flex items-center gap-3">
                          <FileBadge name={d.filename} />
                          <div className="min-w-0">
                            <button
                              type="button"
                              onClick={() => setReading(d)}
                              title={d.filename}
                              className="block max-w-[260px] truncate rounded text-start font-medium text-ink underline decoration-ink-3/40 underline-offset-4 hover:text-primary hover:decoration-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                            >
                              <span className="sr-only">{t('Read')} </span>
                              <bdi>{d.filename}</bdi>
                            </button>
                            <p className="text-2xs text-ink-3">
                              {t('Version {version}', { version: d.version })}
                              {d.uploaded_by && <> · {t('by {name}', { name: d.uploaded_by })}</>}
                              {d.restricted && <span className="md:hidden"> · {t('Restricted')}</span>}
                            </p>
                          </div>
                        </div>
                      </Td>
                      <Td className="hidden whitespace-nowrap md:table-cell">{formatDate(d.uploaded_at)}</Td>
                      {showAccess && (
                        <Td className="hidden py-2 md:table-cell">
                          <AccessCell
                            doc={d}
                            departments={departments.data}
                            onEdit={canManage && (departmentsFeature !== false || d.restricted) ? () => setAccessDoc(d) : undefined}
                          />
                        </Td>
                      )}
                      {reviews && (
                        <Td className="hidden py-2 sm:table-cell">
                          <ReviewDateCell doc={d} onEdit={() => setReviewing(d)} />
                        </Td>
                      )}
                      <Td className="hidden text-end tabular sm:table-cell">{formatNumber(d.total_chunks)}</Td>
                      <Td>
                        {d.status === 'ready' ? (
                          <Badge tone="accent" dot>{t('Ready')}</Badge>
                        ) : d.status === 'archived' ? (
                          <Badge tone="neutral" dot>{t('Archived')}</Badge>
                        ) : (
                          <Badge tone="neutral">{humanize(d.status)}</Badge>
                        )}
                      </Td>
                      {canManage && (
                        <Td className="text-end">
                          <div className="flex justify-end gap-1">
                            {d.status === 'archived' ? (
                              <Button variant="ghost" size="sm" icon={<ArchiveRestore className="h-3.5 w-3.5" />} onClick={() => setAction({ kind: 'unarchive', doc: d })} aria-label={t('Restore {file}', { file: d.filename })}>
                                <span className={actionLabel}>{t('Restore')}</span>
                              </Button>
                            ) : (
                              <Button variant="ghost" size="sm" icon={<Archive className="h-3.5 w-3.5" />} onClick={() => setAction({ kind: 'archive', doc: d })} aria-label={t('Archive {file}', { file: d.filename })}>
                                <span className={actionLabel}>{t('Archive')}</span>
                              </Button>
                            )}
                            <Button variant="danger-ghost" size="sm" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setAction({ kind: 'delete', doc: d })} aria-label={t('Delete {file}', { file: d.filename })}>
                              <span className={actionLabel}>{t('Delete')}</span>
                            </Button>
                          </div>
                        </Td>
                      )}
                    </Tr>
                  ))}
                </tbody>
              </Table>
              <Pagination page={safePage} pageCount={pageCount} total={filtered.length} pageSize={PAGE_SIZE} onPage={setPage} noun={t('documents')} />
            </>
          )}
        </div>
      </Card>

      {canManage && (
        <Alert tone="info" className="mt-6" title={t('About archiving')}>
          {t('Archiving takes a document out of the assistant’s answers without deleting it, and can be undone at any time. Archived documents still count toward your storage; delete a document to remove it for good.')}
        </Alert>
      )}

      <DocumentTextDialog doc={reading} onClose={() => setReading(null)} />
      {reviews && <DocumentReviewDialog doc={reviewing} onClose={() => setReviewing(null)} />}
      {showAccess && canManage && <DocumentAccessDialog doc={accessDoc} onClose={() => setAccessDoc(null)} />}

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
              {tNodes('{file} will stop informing the assistant’s answers. You can restore it later.', { file: <strong className="font-medium text-ink">{action?.doc.filename}</strong> })}
            </>
          ) : (
            <>
              {tNodes('{file} will inform the assistant’s answers again.', { file: <strong className="font-medium text-ink">{action?.doc.filename}</strong> })}
            </>
          )
        }
        confirmLabel={action?.kind === 'delete' ? t('Delete document') : action?.kind === 'archive' ? t('Archive') : t('Restore')}
        onConfirm={() => void runAction()}
      />
    </div>
  );
}
