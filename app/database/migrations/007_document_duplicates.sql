-- Duplicate uploads (see _ingest_upload in app/routes/Admin_document_operations.py). Within a company,
-- a document that isn't deleted may not share its content or its file name with another one:
--   * the same content again is refused (it would only double every chunk the assistant retrieves);
--   * a new file under an existing name replaces the old document, as its next version, and only when
--     the admin asks for it.
-- These indexes back those checks up if two uploads race. Safe to run more than once.

-- SHA-256 of the uploaded bytes, hex. NULL for documents uploaded before this migration: their
-- content is unknown, so only their file name is checked.
ALTER TABLE public.documents ADD COLUMN IF NOT EXISTS content_sha256 text
    CHECK (content_sha256 IS NULL OR content_sha256 ~ '^[0-9a-f]{64}$');

CREATE UNIQUE INDEX IF NOT EXISTS documents_company_content_live_key
    ON public.documents (company_id, content_sha256)
    WHERE status <> 'deleted' AND content_sha256 IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS documents_company_filename_live_key
    ON public.documents (company_id, lower(filename))
    WHERE status <> 'deleted';
