-- Company-scoped cache of final chat answers (see app/RAG/response_cache.py).
-- Safe to run more than once.

CREATE TABLE IF NOT EXISTS public.llm_response_cache (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id          uuid NOT NULL REFERENCES public.companies (company_id) ON DELETE CASCADE,
    cache_key           text NOT NULL,
    -- prompt template + model chain + sampling + retrieval settings + access scope
    generation_fp       text NOT NULL,
    -- the exact retrieved chunks (document, chunk index, text hash) the answer was generated from
    context_fp          text NOT NULL,
    question_normalized text NOT NULL,
    question_embedding  real[] NOT NULL,
    answer              text NOT NULL,
    confidence          real NOT NULL,
    document_ids        uuid[] NOT NULL,
    model               text,
    prompt_tokens       integer NOT NULL DEFAULT 0,
    completion_tokens   integer NOT NULL DEFAULT 0,
    hit_count           integer NOT NULL DEFAULT 0,
    created_at          timestamptz NOT NULL DEFAULT now(),
    last_hit_at         timestamptz,
    expires_at          timestamptz NOT NULL,
    CONSTRAINT llm_response_cache_company_key UNIQUE (company_id, cache_key)
);

CREATE INDEX IF NOT EXISTS llm_response_cache_lookup_idx
    ON public.llm_response_cache (company_id, generation_fp, context_fp);

CREATE INDEX IF NOT EXISTS llm_response_cache_documents_idx
    ON public.llm_response_cache USING gin (document_ids);

-- Backend-only table: RLS on with no policies, so the anon and authenticated roles
-- (Supabase REST / client SDKs) can neither read nor write it.
ALTER TABLE public.llm_response_cache ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.llm_response_cache FROM anon, authenticated;
