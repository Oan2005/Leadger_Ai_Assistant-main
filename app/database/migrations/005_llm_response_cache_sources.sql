-- Citations shown with a cached answer (see app/RAG/citations.py): the files and sections the
-- original answer cited, as [{"document_id", "filename", "sections": [...]}].
-- Additive and safe to run more than once. Run it before deploying the code that reads it: until
-- then, cache lookups and stores fail and every chat answer is generated fresh.

ALTER TABLE public.llm_response_cache
    ADD COLUMN IF NOT EXISTS sources jsonb NOT NULL DEFAULT '[]'::jsonb;
