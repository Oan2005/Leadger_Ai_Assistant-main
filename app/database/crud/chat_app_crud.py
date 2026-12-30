"""What the chat apps (app/chat_apps/) need to know about the person who wrote and their last turns."""
from psycopg2.extras import RealDictCursor

from app.database.db_connection import connect_to_database


def member_by_email(company_id: str, email: str) -> dict | None:
    """The company's member with this email: {"profile" (get_user_by_id's dict), "namespace"}. None for
    anyone else, and for a member whose sign-in was deleted or banned, who can't use the website either."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """SELECT u.user_id, u.company_id, u.full_name, u.email, u.role, u.phone, c.namespace
               FROM public.users u
               JOIN public.companies c ON c.company_id = u.company_id
               JOIN auth.users au ON au.id = u.user_id
               WHERE u.company_id = %s AND lower(btrim(u.email)) = lower(btrim(%s))
                 AND au.deleted_at IS NULL AND (au.banned_until IS NULL OR au.banned_until <= now())""",
            (company_id, email),
        )
        rows = cur.fetchall()
    if len(rows) != 1:
        return None
    profile = dict(rows[0])
    return {"namespace": profile.pop("namespace"), "profile": profile}


def recent_turns(company_id: str, user_id: str, session_id: str, minutes: int, limit: int) -> list[dict]:
    """This person's latest turns in one chat, oldest first: [{"question", "answer"}]."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """SELECT question, answer FROM public.conversations
               WHERE company_id = %s AND user_id = %s AND session_id::text = %s
                 AND created_at > now() - make_interval(mins => %s)
               ORDER BY created_at DESC LIMIT %s""",
            (company_id, user_id, session_id, minutes, limit),
        )
        return [dict(row) for row in reversed(cur.fetchall())]
