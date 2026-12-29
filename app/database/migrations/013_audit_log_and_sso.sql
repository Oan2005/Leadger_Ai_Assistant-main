-- Audit log and Google / Microsoft sign-in (Max plan).
--   * audit_log: who did what in a workspace. app/audit.py writes it and app/routes/audit_route.py
--     reads it. It is recorded on every plan, so a company that upgrades already has its history;
--     only viewing it needs Max.
--   * companies.sso_required: members other than admins must sign in with Google or Microsoft.
--   * companies.sso_domain: people who sign in with Google or Microsoft with a verified email at
--     this domain join the company as employees, without an invitation. One company per domain.
--   * sso_join_blocks: people an admin removed, who can't rejoin through sso_domain.
-- Additive and safe to run more than once. Run it before deploying the code that uses it.

CREATE TABLE IF NOT EXISTS public.audit_log (
    audit_id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id    uuid NOT NULL REFERENCES public.companies (company_id) ON DELETE CASCADE,
    -- Who did it, copied when it happened, so the entry still names them after they leave. No
    -- foreign key for the same reason.
    actor_user_id uuid,
    actor_name    text,
    actor_email   text,
    actor_role    text,
    -- "<area>.<what happened>", e.g. member.invited, document.deleted (app/audit.py lists them).
    action        text NOT NULL CHECK (action ~ '^[a-z_]+\.[a-z_]+$'),
    target_type   text,
    target_id     text,
    target_label  text,
    details       jsonb NOT NULL DEFAULT '{}'::jsonb,
    ip_address    text,
    user_agent    text,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- The audit log page: a company's newest entries first.
CREATE INDEX IF NOT EXISTS audit_log_company_created_idx
    ON public.audit_log (company_id, created_at DESC, audit_id DESC);
-- Removing entries older than the retention period (AUDIT_RETENTION_DAYS, a year by default).
CREATE INDEX IF NOT EXISTS audit_log_created_idx ON public.audit_log (created_at);

-- Entries are never edited. Deleting stays possible: a deleted workspace takes its log with it, and
-- old entries are removed after the retention period.
CREATE OR REPLACE FUNCTION public.audit_log_read_only() RETURNS trigger
    LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
    RAISE EXCEPTION 'audit log entries cannot be changed';
END $$;

DROP TRIGGER IF EXISTS audit_log_read_only ON public.audit_log;
CREATE TRIGGER audit_log_read_only BEFORE UPDATE ON public.audit_log
    FOR EACH ROW EXECUTE FUNCTION public.audit_log_read_only();

-- The app reads it through its own database connection; nothing goes through Supabase's public API.
ALTER TABLE public.audit_log ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.audit_log FROM anon, authenticated;
REVOKE ALL ON FUNCTION public.audit_log_read_only() FROM PUBLIC, anon, authenticated;

ALTER TABLE public.companies ADD COLUMN IF NOT EXISTS sso_required boolean NOT NULL DEFAULT false;
ALTER TABLE public.companies ADD COLUMN IF NOT EXISTS sso_domain text;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'companies_sso_domain_check') THEN
        ALTER TABLE public.companies ADD CONSTRAINT companies_sso_domain_check CHECK (
            sso_domain IS NULL
            OR sso_domain ~ '^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$'
        );
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS companies_sso_domain_key
    ON public.companies (sso_domain) WHERE sso_domain IS NOT NULL;

-- People an admin removed from a company. They can't come back through sso_domain while their
-- Google or Microsoft account still works; a new invitation still lets them in.
CREATE TABLE IF NOT EXISTS public.sso_join_blocks (
    company_id uuid NOT NULL REFERENCES public.companies (company_id) ON DELETE CASCADE,
    email      text NOT NULL CHECK (email = lower(btrim(email))),
    blocked_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, email)
);

ALTER TABLE public.sso_join_blocks ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.sso_join_blocks FROM anon, authenticated;
