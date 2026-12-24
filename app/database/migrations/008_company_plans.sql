-- Subscription plans (see app/plans.py for what each plan allows).
--   * companies.plan: the company's plan. Companies that exist when this runs keep today's limits
--     (Pro: 10,000 chunks); companies registered afterwards start on Free.
--   * company_daily_usage: questions answered per company per UTC day, for the daily limit.
-- Safe to run more than once.

-- Added with DEFAULT 'pro' so existing rows get Pro, then the default for new rows becomes 'free'.
ALTER TABLE public.companies ADD COLUMN IF NOT EXISTS plan text NOT NULL DEFAULT 'pro';
ALTER TABLE public.companies ALTER COLUMN plan SET DEFAULT 'free';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'companies_plan_check') THEN
        ALTER TABLE public.companies
            ADD CONSTRAINT companies_plan_check CHECK (plan IN ('free', 'pro', 'max'));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.company_daily_usage (
    company_id uuid    NOT NULL REFERENCES public.companies (company_id) ON DELETE CASCADE,
    day        date    NOT NULL,
    questions  integer NOT NULL DEFAULT 0 CHECK (questions >= 0),
    PRIMARY KEY (company_id, day)
);

-- Backend-only table, like hr_requests: no access for the anon and authenticated roles.
ALTER TABLE public.company_daily_usage ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.company_daily_usage FROM anon, authenticated;
