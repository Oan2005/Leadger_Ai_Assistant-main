-- Invitation revocation (see app/routes/invitations_route.py and app/database/crud/invitation_crud.py).
-- Safe to run more than once. Run it before deploying the backend that reads `revoked_at`.

BEGIN;

ALTER TABLE public.invitations
    ADD COLUMN IF NOT EXISTS revoked_at timestamptz,
    -- ON DELETE SET NULL so a revocation never blocks deleting the admin who made it.
    ADD COLUMN IF NOT EXISTS revoked_by uuid REFERENCES auth.users (id) ON DELETE SET NULL;

-- An invitation ends either accepted or revoked, never both.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.invitations'::regclass
          AND conname = 'invitations_not_accepted_and_revoked'
    ) THEN
        ALTER TABLE public.invitations
            ADD CONSTRAINT invitations_not_accepted_and_revoked
            CHECK (accepted_at IS NULL OR revoked_at IS NULL);
    END IF;
END $$;

-- Phone numbers used to be unique across every invitation ever sent, so a revoked invitation
-- would keep its number forever and the admin couldn't re-invite the same person (for example
-- after fixing a mistyped email). Revoked rows now release the number; pending, expired and
-- accepted invitations still reserve it exactly as before. The index keeps the old constraint's
-- name, which the backend maps to "This phone number is already used in another invitation."
ALTER TABLE public.invitations DROP CONSTRAINT IF EXISTS invitations_phone_key;
CREATE UNIQUE INDEX IF NOT EXISTS invitations_phone_key
    ON public.invitations (phone)
    WHERE revoked_at IS NULL;

-- Serves the admin invitations list (one company, newest first).
CREATE INDEX IF NOT EXISTS invitations_company_created_idx
    ON public.invitations (company_id, created_at DESC);

COMMIT;
