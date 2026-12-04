-- Company namespaces are unique regardless of case (see app/models/pydantic_classes/auth_pydantic.py).
-- Safe to run more than once.
--
-- The backend lowercases a namespace before using it in Pinecone, but `companies_namespace_key`
-- compared the raw text, so "Acme" and "acme" were two different companies in the database and
-- the same Pinecone namespace, which would let one company read the other's documents. Signups
-- now store namespaces in lowercase; this index enforces it for every row, and makes the database
-- (not a racy check-then-create) the authority when two signups ask for the same namespace.
--
-- Fails, without changing anything, if two existing companies differ only by case; rename one first:
--   SELECT LOWER(namespace), array_agg(company_id) FROM companies GROUP BY 1 HAVING COUNT(*) > 1;

CREATE UNIQUE INDEX IF NOT EXISTS companies_namespace_lower_key
    ON public.companies (LOWER(namespace));
