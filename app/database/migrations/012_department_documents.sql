-- Department documents (Max plan): documents only some departments can see, such as manager-only
-- policies. A person can be in several departments. Admins and HR see every document.
-- Additive and safe to run more than once. Run it before deploying the code that uses it.
--
-- The rule lives in departments_crud.document_access(): a ready document is visible to an employee
-- when it isn't restricted, or when they are in one of its departments. A restricted document whose
-- departments are all deleted stays restricted (only admins and HR), so deleting a department never
-- opens a document to everyone.

CREATE TABLE IF NOT EXISTS public.departments (
    department_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id    uuid NOT NULL REFERENCES public.companies (company_id) ON DELETE CASCADE,
    name          text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 60),
    created_by    uuid REFERENCES public.users (user_id) ON DELETE SET NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    -- Lets the tables below require that a department belongs to the same company as the row.
    CONSTRAINT departments_company_department_key UNIQUE (company_id, department_id)
);

-- One name per company, compared case-insensitively.
CREATE UNIQUE INDEX IF NOT EXISTS departments_company_name_key
    ON public.departments (company_id, lower(btrim(name)));

-- Who is in which department.
CREATE TABLE IF NOT EXISTS public.user_departments (
    user_id       uuid NOT NULL REFERENCES public.users (user_id) ON DELETE CASCADE,
    department_id uuid NOT NULL,
    company_id    uuid NOT NULL,
    added_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, department_id),
    FOREIGN KEY (company_id, department_id)
        REFERENCES public.departments (company_id, department_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS user_departments_department_idx ON public.user_departments (department_id);

-- Off: every member of the company can get answers from the document (as before this migration).
-- On: only members of its departments (document_departments), plus admins and HR.
ALTER TABLE public.documents ADD COLUMN IF NOT EXISTS restricted boolean NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS public.document_departments (
    document_id   uuid NOT NULL REFERENCES public.documents (document_id) ON DELETE CASCADE,
    department_id uuid NOT NULL,
    company_id    uuid NOT NULL,
    PRIMARY KEY (document_id, department_id),
    FOREIGN KEY (company_id, department_id)
        REFERENCES public.departments (company_id, department_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS document_departments_department_idx ON public.document_departments (department_id);

-- Departments an invited person joins when they accept. Ids of departments deleted meanwhile are
-- skipped then.
ALTER TABLE public.invitations ADD COLUMN IF NOT EXISTS department_ids uuid[] NOT NULL DEFAULT '{}';

-- The app reads these tables through its own database connection; nothing goes through
-- Supabase's public API.
ALTER TABLE public.departments ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_departments ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.document_departments ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.departments, public.user_departments, public.document_departments FROM anon, authenticated;
