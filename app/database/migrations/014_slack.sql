-- Slack (Max plan): the Slack workspace a company connected, so its members can ask the assistant
-- there. app/chat_apps/slack.py uses it; the feature stays off until the SLACK_* settings are set.
--   * One Slack workspace per company, and one company per Slack workspace.
--   * bot_token is encrypted by the app (SLACK_TOKEN_KEY); the database never sees the real one.
-- Additive and safe to run more than once. Run it before deploying the code that uses it.

CREATE TABLE IF NOT EXISTS public.slack_connections (
    company_id   uuid PRIMARY KEY REFERENCES public.companies (company_id) ON DELETE CASCADE,
    team_id      text NOT NULL CONSTRAINT slack_connections_team_key UNIQUE,
    team_name    text NOT NULL,
    bot_user_id  text NOT NULL,
    bot_token    text NOT NULL,
    -- Who connected it. No foreign key: the connection keeps working after they leave.
    connected_by uuid,
    connected_at timestamptz NOT NULL DEFAULT now()
);

-- The app reads it through its own database connection; nothing goes through Supabase's public API.
ALTER TABLE public.slack_connections ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.slack_connections FROM anon, authenticated;
