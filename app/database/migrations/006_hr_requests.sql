-- HR escalation (see app/routes/hr_requests_route.py): an employee sends a question the assistant
-- couldn't answer well to their company's HR, and HR replies.
-- Safe to run more than once.

CREATE TABLE IF NOT EXISTS public.hr_requests (
    request_id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id      uuid NOT NULL REFERENCES public.companies (company_id) ON DELETE CASCADE,
    -- The asker. Removing the user removes their requests, as it does for their account.
    user_id         uuid NOT NULL REFERENCES public.users (user_id) ON DELETE CASCADE,
    -- The chat turn the request came from, when there is one. No foreign key: the turn is stored in
    -- the background and may not exist yet when the employee clicks "Ask HR".
    conversation_id uuid,
    question        text NOT NULL CHECK (length(btrim(question)) BETWEEN 1 AND 4000),
    status          text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered', 'closed')),
    hr_reply        text CHECK (hr_reply IS NULL OR length(btrim(hr_reply)) BETWEEN 1 AND 8000),
    handled_by      uuid REFERENCES public.users (user_id) ON DELETE SET NULL,
    handled_at      timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT hr_requests_answered_has_reply CHECK (status <> 'answered' OR hr_reply IS NOT NULL)
);

-- One request per chat turn, so a double click doesn't file it twice.
CREATE UNIQUE INDEX IF NOT EXISTS hr_requests_conversation_idx
    ON public.hr_requests (conversation_id) WHERE conversation_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS hr_requests_queue_idx
    ON public.hr_requests (company_id, status, created_at DESC);

CREATE INDEX IF NOT EXISTS hr_requests_asker_idx
    ON public.hr_requests (user_id, created_at DESC);

-- Backend-only table, like llm_response_cache: no access for the anon and authenticated roles.
ALTER TABLE public.hr_requests ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.hr_requests FROM anon, authenticated;
