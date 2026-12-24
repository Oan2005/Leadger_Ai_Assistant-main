-- Missing-policy suggestions (app/routes/policy_gaps_route.py): a topic HR or an admin has marked
-- as handled, for example after uploading a policy that covers it. Questions asked before
-- handled_at stop counting towards that topic's suggestion; newer ones bring it back.
-- Safe to run more than once.

CREATE TABLE IF NOT EXISTS public.policy_gap_reviews (
    company_id uuid NOT NULL REFERENCES public.companies (company_id) ON DELETE CASCADE,
    topic      text NOT NULL CHECK (length(btrim(topic)) BETWEEN 1 AND 64),
    handled_at timestamptz NOT NULL DEFAULT now(),
    -- Who marked it. Removing that person keeps the mark.
    handled_by uuid REFERENCES public.users (user_id) ON DELETE SET NULL,
    PRIMARY KEY (company_id, topic)
);

-- Only the backend (service connection) reads and writes this table.
ALTER TABLE public.policy_gap_reviews ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.policy_gap_reviews FROM anon, authenticated;

-- The suggestions, exports and analytics read a company's conversations by date and join each to
-- its analysis; neither lookup had an index.
CREATE INDEX IF NOT EXISTS conversations_company_created_idx
    ON public.conversations (company_id, created_at DESC);
CREATE INDEX IF NOT EXISTS conversation_analysis_conversation_idx
    ON public.conversation_analysis (conversation_id);
