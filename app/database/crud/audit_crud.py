"""The audit log (migration 013). app/audit.py decides what is written; this module only stores and
reads entries.

Every read takes the caller's ``company_id`` (from their own user record, never the request) and
only returns that company's entries.
"""
import json
from datetime import datetime

from psycopg2.extras import RealDictCursor

from app.database.db_connection import connect_to_database

_COLUMNS = ("company_id", "actor_user_id", "actor_name", "actor_email", "actor_role", "action",
            "target_type", "target_id", "target_label", "details", "ip_address", "user_agent")


def insert(entry: dict) -> None:
    values = [entry.get(column) for column in _COLUMNS]
    values[_COLUMNS.index("details")] = json.dumps(entry.get("details") or {}, default=str)
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO public.audit_log ({', '.join(_COLUMNS)}) VALUES ({', '.join(['%s'] * len(_COLUMNS))})",
            values,
        )


def _filters(company_id: str, prefix: str | None, actor_id: str | None, since: datetime | None) -> tuple[str, dict]:
    where = ["company_id = %(company_id)s"]
    params: dict = {"company_id": company_id}
    if prefix:
        # Prefixes come from app/audit.py's fixed list of areas, never from the request as typed.
        where.append("action LIKE %(prefix)s")
        params["prefix"] = prefix + ".%"
    if actor_id:
        where.append("actor_user_id = %(actor_id)s")
        params["actor_id"] = actor_id
    if since:
        where.append("created_at >= %(since)s")
        params["since"] = since
    return " AND ".join(where), params


_SELECT = """
    SELECT audit_id::text, created_at, actor_user_id::text, actor_name, actor_email, actor_role, action,
           target_type, target_id, target_label, details, ip_address
    FROM public.audit_log
"""


def list_entries(company_id: str, *, prefix: str | None = None, actor_id: str | None = None,
                 since: datetime | None = None, before: tuple[datetime, str] | None = None,
                 limit: int = 50) -> list[dict]:
    """The company's entries, newest first. ``before`` is the (created_at, audit_id) of the last entry
    of the previous page."""
    where, params = _filters(company_id, prefix, actor_id, since)
    if before:
        where += " AND (created_at, audit_id) < (%(before_at)s, %(before_id)s::uuid)"
        params.update(before_at=before[0], before_id=before[1])
    params["limit"] = limit
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"{_SELECT} WHERE {where} ORDER BY created_at DESC, audit_id DESC LIMIT %(limit)s", params)
        return [dict(row) for row in cur.fetchall()]


def entry_time(company_id: str, audit_id: str) -> datetime | None:
    """When one of the company's entries was written (to continue a list after it)."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT created_at FROM public.audit_log WHERE company_id = %s AND audit_id = %s",
                    (company_id, audit_id))
        row = cur.fetchone()
    return row[0] if row else None


def actors(company_id: str) -> list[dict]:
    """Everyone who appears in the company's log as the person who did something, by name."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """SELECT DISTINCT ON (actor_user_id) actor_user_id::text AS user_id, actor_name AS name,
                      actor_email AS email
               FROM public.audit_log
               WHERE company_id = %s AND actor_user_id IS NOT NULL
               ORDER BY actor_user_id, created_at DESC""",
            (company_id,),
        )
        rows = [dict(row) for row in cur.fetchall()]
    return sorted(rows, key=lambda r: ((r["name"] or r["email"] or "").lower(), r["user_id"]))


def purge_older_than(days: int) -> int:
    """Removes every company's entries older than ``days``; returns how many."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM public.audit_log WHERE created_at < now() - make_interval(days => %s)", (days,))
        return cur.rowcount
