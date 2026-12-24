-- Approved answers (Pro and Max plans): HR writes or corrects an answer once, and the assistant
-- gives it whenever an employee asks that question again (app/RAG/approved_answers.py).
-- Additive and safe to run more than once. Run it before deploying the code that uses it.

CREATE TABLE IF NOT EXISTS public.approved_answers (
    answer_id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id             uuid NOT NULL REFERENCES public.companies (company_id) ON DELETE CASCADE,
    -- The language of the answer; only questions asked in this language can get it.
    language               text NOT NULL CHECK (language IN ('en', 'ar')),
    answer                 text NOT NULL CHECK (length(btrim(answer)) BETWEEN 1 AND 8000),
    active                 boolean NOT NULL DEFAULT true,
    -- Where it came from, when it corrects a chat answer or reuses an HR reply. No foreign key to
    -- conversations (the turn is stored in the background, as for hr_requests).
    source_conversation_id uuid,
    source_request_id      uuid REFERENCES public.hr_requests (request_id) ON DELETE SET NULL,
    created_by             uuid REFERENCES public.users (user_id) ON DELETE SET NULL,
    updated_by             uuid REFERENCES public.users (user_id) ON DELETE SET NULL,
    created_at             timestamptz NOT NULL DEFAULT now(),
    updated_at             timestamptz NOT NULL DEFAULT now(),
    use_count              integer NOT NULL DEFAULT 0,
    last_used_at           timestamptz
);

CREATE INDEX IF NOT EXISTS approved_answers_company_idx
    ON public.approved_answers (company_id, active, language);
CREATE INDEX IF NOT EXISTS approved_answers_source_conversation_idx
    ON public.approved_answers (source_conversation_id) WHERE source_conversation_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS approved_answers_source_request_idx
    ON public.approved_answers (source_request_id) WHERE source_request_id IS NOT NULL;

-- The ways of asking each approved answer's question (one or more), with their embeddings.
CREATE TABLE IF NOT EXISTS public.approved_answer_questions (
    question_id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    answer_id           uuid NOT NULL REFERENCES public.approved_answers (answer_id) ON DELETE CASCADE,
    -- Repeated from the answer so every lookup filters on the company directly.
    company_id          uuid NOT NULL REFERENCES public.companies (company_id) ON DELETE CASCADE,
    position            smallint NOT NULL DEFAULT 0,
    question            text NOT NULL CHECK (length(btrim(question)) BETWEEN 1 AND 500),
    question_normalized text NOT NULL,
    question_embedding  real[] NOT NULL,
    -- One question has at most one approved answer in a company.
    CONSTRAINT approved_answer_questions_unique UNIQUE (company_id, question_normalized)
);

CREATE INDEX IF NOT EXISTS approved_answer_questions_answer_idx
    ON public.approved_answer_questions (answer_id, position);

-- Which approved answer a chat turn was given, if any.
ALTER TABLE public.conversations
    ADD COLUMN IF NOT EXISTS approved_answer_id uuid REFERENCES public.approved_answers (answer_id) ON DELETE SET NULL;

-- Backend-only tables, like llm_response_cache: no access for the anon and authenticated roles.
ALTER TABLE public.approved_answers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.approved_answer_questions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.approved_answers FROM anon, authenticated;
REVOKE ALL ON public.approved_answer_questions FROM anon, authenticated;
