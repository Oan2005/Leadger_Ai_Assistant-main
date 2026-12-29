"""Google and Microsoft sign-in settings (migration 013) and the lookups app/auth/sso.py needs."""
from psycopg2 import errors
from psycopg2.extras import RealDictCursor

from app.database.crud.invitation_crud import _status_sql
from app.database.db_connection import connect_to_database

# Supabase's names for the providers app/auth/sso.py offers.
SSO_PROVIDERS = ("google", "azure")


class DomainTaken(Exception):
    """Another company already lets people join with this email domain."""


def company_settings(company_id: str) -> dict | None:
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT company_id::text, company_name, plan, sso_required, sso_domain FROM public.companies "
                    "WHERE company_id = %s", (company_id,))
        row = cur.fetchone()
    return dict(row) if row else None


def company_for_domain(domain: str) -> dict | None:
    """The company that people with an email at ``domain`` may join, if any."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT company_id::text, company_name, plan, sso_required, sso_domain FROM public.companies "
                    "WHERE sso_domain = %s", (domain,))
        row = cur.fetchone()
    return dict(row) if row else None


def save_settings(company_id: str, sso_required: bool, sso_domain: str | None) -> dict | None:
    try:
        with connect_to_database() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """UPDATE public.companies SET sso_required = %s, sso_domain = %s WHERE company_id = %s
                   RETURNING company_id::text, company_name, plan, sso_required, sso_domain""",
                (sso_required, sso_domain, company_id),
            )
            row = cur.fetchone()
    except errors.UniqueViolation as e:
        if e.diag.constraint_name == "companies_sso_domain_key":
            raise DomainTaken() from None
        raise
    return dict(row) if row else None


def pending_invitation(email: str) -> dict | None:
    """The newest invitation for this email that can still be accepted, in any company."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""SELECT id::text, email, company_id::text, role, token_hash, phone
                FROM public.invitations
                WHERE LOWER(TRIM(email)) = LOWER(TRIM(%s)) AND {_status_sql()} = 'pending'
                ORDER BY created_at DESC
                LIMIT 1""",
            (email,),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def block_rejoining(company_id: str, email: str) -> None:
    """Someone an admin removed can't come back through the company's email domain."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO public.sso_join_blocks (company_id, email) VALUES (%s, lower(btrim(%s)))
               ON CONFLICT (company_id, email) DO UPDATE SET blocked_at = now()""",
            (company_id, email),
        )


def rejoining_blocked(company_id: str, email: str) -> bool:
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT EXISTS (SELECT 1 FROM public.sso_join_blocks WHERE company_id = %s "
                    "AND email = lower(btrim(%s)))", (company_id, email))
        return cur.fetchone()[0]


def verified_identities(user_id: str) -> list[dict]:
    """The Google and Microsoft accounts linked to this sign-in account whose email the provider
    confirmed, most recently used first: [{"provider", "email"}]."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """SELECT provider, lower(identity_data->>'email') AS email
               FROM auth.identities
               WHERE user_id = %s AND provider = ANY(%s)
                 AND identity_data->>'email_verified' = 'true' AND identity_data->>'email' IS NOT NULL
               ORDER BY last_sign_in_at DESC NULLS LAST, created_at DESC""",
            (user_id, list(SSO_PROVIDERS)),
        )
        return [dict(row) for row in cur.fetchall()]


def only_sso_identities(user_id: str) -> bool:
    """True when the sign-in account has no way in other than Google or Microsoft (no password):
    the account a refused Google or Microsoft sign-in has just created."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT NOT EXISTS (SELECT 1 FROM auth.identities WHERE user_id = %s AND provider <> ALL(%s))",
                    (user_id, list(SSO_PROVIDERS)))
        return cur.fetchone()[0]


def remove_profile(user_id: str) -> None:
    """Undoes a join that couldn't be completed."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM public.users WHERE user_id = %s", (user_id,))
