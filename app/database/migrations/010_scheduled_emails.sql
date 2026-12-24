-- 010: weekly HR report emails and document review reminders (Pro and Max plans).
--
-- Run once, after 009. Safe to re-run: the backfill below only happens when review_by is added.

-- Documents get a "review by" date. New uploads default to a year later; the admin can change or
-- clear it. The app emails admins once when a document is 30 days from that date and once when it
-- passes; review_notice remembers which of the two went out for the current date and is cleared
-- whenever the date changes, so each one is sent once.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = 'documents' AND column_name = 'review_by') THEN
        ALTER TABLE public.documents ADD COLUMN review_by date;
        -- Existing documents: a year after they were uploaded (uploaded_at is UTC).
        UPDATE public.documents SET review_by = (uploaded_at + INTERVAL '12 months')::date
        WHERE status <> 'deleted' AND uploaded_at IS NOT NULL;
    END IF;
END $$;

ALTER TABLE public.documents ALTER COLUMN review_by SET DEFAULT (CURRENT_DATE + INTERVAL '12 months')::date;
ALTER TABLE public.documents
    ADD COLUMN IF NOT EXISTS reviewed_at   timestamptz,
    ADD COLUMN IF NOT EXISTS reviewed_by   uuid REFERENCES public.users (user_id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS review_notice text CHECK (review_notice IN ('due_soon', 'overdue'));

-- When the weekly report goes out: on report_day (ISO: 1 = Monday ... 7 = Sunday) at 08:00 in the
-- company's time zone (an IANA name such as Asia/Riyadh; NULL means UTC).
ALTER TABLE public.companies
    ADD COLUMN IF NOT EXISTS report_day smallint NOT NULL DEFAULT 1 CHECK (report_day BETWEEN 1 AND 7),
    ADD COLUMN IF NOT EXISTS timezone   text CHECK (timezone IS NULL OR length(timezone) BETWEEN 1 AND 64);

-- Each admin's and HR member's email choices. No row means the defaults: both emails on, in English.
-- language follows the language they last used the app in.
CREATE TABLE IF NOT EXISTS public.notification_settings (
    user_id          uuid PRIMARY KEY REFERENCES public.users (user_id) ON DELETE CASCADE,
    language         text NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'ar')),
    weekly_report    boolean NOT NULL DEFAULT true,
    review_reminders boolean NOT NULL DEFAULT true,
    updated_at       timestamptz NOT NULL DEFAULT now()
);

-- One row per company, email kind and period (the local date it was due), claimed before sending so
-- a restart, a retry or a second app instance never sends the same email twice.
CREATE TABLE IF NOT EXISTS public.scheduled_emails (
    company_id uuid NOT NULL REFERENCES public.companies (company_id) ON DELETE CASCADE,
    kind       text NOT NULL CHECK (kind IN ('weekly_report', 'review_reminder')),
    period     date NOT NULL,
    status     text NOT NULL CHECK (status IN ('sending', 'sent', 'skipped', 'failed')),
    attempts   smallint NOT NULL DEFAULT 1,
    recipients smallint NOT NULL DEFAULT 0,
    error      text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, kind, period)
);

-- Only the backend (service role) reads or writes these; Supabase's public roles get nothing.
ALTER TABLE public.notification_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.scheduled_emails ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.notification_settings, public.scheduled_emails FROM anon, authenticated;
