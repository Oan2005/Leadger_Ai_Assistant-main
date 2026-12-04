-- Invitation roles match user roles (see app/models/pydantic_classes/roles.py).
-- Safe to run more than once.
--
-- `users.role` allows 'admin', 'hr' and 'employee', but `invitations.role` only allowed 'hr' and
-- 'employee', so inviting an administrator failed with a check-constraint violation even though
-- the account it would create is valid. Both columns now accept the same three lowercase values.

BEGIN;

UPDATE public.invitations SET role = LOWER(TRIM(role)) WHERE role <> LOWER(TRIM(role));

ALTER TABLE public.invitations DROP CONSTRAINT IF EXISTS invitations_role_check;
ALTER TABLE public.invitations
    ADD CONSTRAINT invitations_role_check CHECK (role = ANY (ARRAY['admin', 'hr', 'employee']));

COMMIT;
