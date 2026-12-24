"""Plans and usage counters (migration 008). The limits themselves live in app/plans.py."""
from datetime import date

from app.database.db_connection import connect_to_database
from app.plans import DEFAULT_PLAN, PLANS


def _questions_cap_sql() -> str:
    # Built from app/plans.py constants (plan keys and integers), never from request data.
    cases = " ".join(f"WHEN '{key}' THEN {plan.questions_per_day}" for key, plan in PLANS.items())
    return f"CASE c.plan {cases} ELSE {PLANS[DEFAULT_PLAN].questions_per_day} END"


# One statement, so concurrent questions can't both take the last slot: the row is created for the
# day's first question, and later ones only increment it while it is below the company's limit.
# No row comes back when the limit is reached (or the company doesn't exist).
_RESERVE_QUESTION_SQL = f"""
    WITH cap AS (
        SELECT c.company_id, {_questions_cap_sql()} AS questions_cap
        FROM public.companies c
        WHERE c.company_id = %(company_id)s
    )
    INSERT INTO public.company_daily_usage AS u (company_id, day, questions)
    SELECT company_id, %(day)s, 1 FROM cap WHERE questions_cap > 0
    ON CONFLICT (company_id, day) DO UPDATE SET questions = u.questions + 1
        WHERE u.questions < (SELECT questions_cap FROM cap)
    RETURNING u.questions;
"""


def get_company_plan_key(company_id: str) -> str | None:
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT plan FROM public.companies WHERE company_id = %s;", (company_id,))
        row = cur.fetchone()
    return row[0] if row else None


def reserve_question(company_id: str, day: date) -> bool:
    """Counts one question for the company on ``day``; False (nothing counted) at the limit."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(_RESERVE_QUESTION_SQL, {"company_id": company_id, "day": day})
        return cur.fetchone() is not None


def release_question(company_id: str, day: date) -> None:
    """Gives back a question counted by reserve_question (its answer failed)."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE public.company_daily_usage SET questions = questions - 1
               WHERE company_id = %s AND day = %s AND questions > 0;""",
            (company_id, day),
        )


def questions_used(company_id: str, day: date) -> int:
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT questions FROM public.company_daily_usage WHERE company_id = %s AND day = %s;",
            (company_id, day),
        )
        row = cur.fetchone()
    return row[0] if row else 0


def member_usage(company_id: str, exclude_email: str | None = None) -> tuple[int, int]:
    """(members, pending invitations) for the company. ``exclude_email`` leaves out that address's
    pending invitation: inviting the same person again replaces it rather than adding a seat."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                (SELECT count(*) FROM public.users WHERE company_id = %(company_id)s),
                (SELECT count(*) FROM public.invitations
                 WHERE company_id = %(company_id)s
                   AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at > now()
                   AND (%(email)s::text IS NULL OR lower(trim(email)) <> lower(trim(%(email)s::text))));
            """,
            {"company_id": company_id, "email": exclude_email},
        )
        members, pending = cur.fetchone()
    return int(members), int(pending)


def set_company_plan(company: str, plan_key: str) -> dict | None:
    """Sets the plan of the company whose namespace (case-insensitive) or company_id is ``company``.
    Returns {company_id, company_name, namespace, old_plan, plan}, or None when no company matches."""
    with connect_to_database() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE public.companies AS c SET plan = %(plan)s
            FROM (SELECT company_id, plan AS old_plan FROM public.companies
                  WHERE lower(namespace) = lower(%(company)s) OR company_id::text = %(company)s
                  FOR UPDATE) AS before
            WHERE c.company_id = before.company_id
            RETURNING c.company_id::text, c.company_name, c.namespace, before.old_plan, c.plan;
            """,
            {"company": company, "plan": plan_key},
        )
        rows = cur.fetchall()
        if len(rows) != 1:
            conn.rollback()
            return None
        conn.commit()
    keys = ("company_id", "company_name", "namespace", "old_plan", "plan")
    return dict(zip(keys, rows[0]))


def list_company_plans() -> list[dict]:
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT company_id::text, company_name, namespace, plan FROM public.companies ORDER BY company_name;")
        rows = cur.fetchall()
    return [dict(zip(("company_id", "company_name", "namespace", "plan"), row)) for row in rows]
