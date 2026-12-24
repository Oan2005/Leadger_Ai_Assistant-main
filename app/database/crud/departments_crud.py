"""Departments, who is in them, and which documents they can see (migration 012, Max plan).

Every function takes the caller's ``company_id`` (from their own user record, never the request)
and only reads or changes rows of that company: an id from another company is treated as unknown.
"""
from psycopg2 import errors
from psycopg2.extras import RealDictCursor

from app.database.db_connection import connect_to_database

MAX_DEPARTMENTS = 100
MAX_NAME_CHARS = 60


class DuplicateDepartment(Exception):
    """Another department of the company already has this name."""


class TooManyDepartments(Exception):
    pass


def clean_name(name: str) -> str:
    return " ".join(str(name or "").split())


def _department(row) -> dict:
    out = dict(row)
    out["department_id"] = str(out["department_id"])
    return out


_LIST_SQL = """
    SELECT d.department_id, d.name, d.created_at,
           (SELECT count(*) FROM user_departments ud
             JOIN users u ON u.user_id = ud.user_id AND u.company_id = d.company_id
            WHERE ud.department_id = d.department_id)::int AS members,
           (SELECT count(*) FROM document_departments dd
             JOIN documents doc ON doc.document_id = dd.document_id AND doc.company_id = d.company_id
            WHERE dd.department_id = d.department_id AND doc.status <> 'deleted')::int AS documents
    FROM departments d
    WHERE d.company_id = %(company_id)s
"""


def list_departments(company_id: str) -> list[dict]:
    """The company's departments by name, with how many people and (live) documents each has."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(_LIST_SQL + " ORDER BY lower(d.name)", {"company_id": company_id})
        return [_department(row) for row in cur.fetchall()]


def _get(cur, company_id: str, department_id: str) -> dict | None:
    cur.execute(_LIST_SQL + " AND d.department_id = %(department_id)s",
                {"company_id": company_id, "department_id": department_id})
    row = cur.fetchone()
    return _department(row) if row else None


def create_department(company_id: str, name: str, created_by: str | None) -> dict:
    """Raises DuplicateDepartment or TooManyDepartments."""
    with connect_to_database() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        # Serialises creations per company, so two at once can't both pass the count check.
        cur.execute("SELECT 1 FROM companies WHERE company_id = %s FOR UPDATE", (company_id,))
        cur.execute("SELECT count(*) AS n FROM departments WHERE company_id = %s", (company_id,))
        if cur.fetchone()["n"] >= MAX_DEPARTMENTS:
            raise TooManyDepartments()
        try:
            cur.execute(
                """INSERT INTO departments (company_id, name, created_by) VALUES (%s, %s, %s)
                   RETURNING department_id""",
                (company_id, clean_name(name), created_by),
            )
        except errors.UniqueViolation as e:
            raise DuplicateDepartment() from e
        return _get(cur, company_id, str(cur.fetchone()["department_id"]))


def rename_department(company_id: str, department_id: str, name: str) -> dict | None:
    """None when the department isn't the company's. Raises DuplicateDepartment."""
    with connect_to_database() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        try:
            cur.execute("UPDATE departments SET name = %s WHERE company_id = %s AND department_id = %s",
                        (clean_name(name), company_id, department_id))
        except errors.UniqueViolation as e:
            raise DuplicateDepartment() from e
        if cur.rowcount == 0:
            return None
        return _get(cur, company_id, department_id)


def delete_department(company_id: str, department_id: str) -> dict | None:
    """Deletes the department and its memberships. Documents restricted to it stay restricted; the
    result counts those it was the last department of, now visible only to admins and HR. None when
    the department isn't the company's."""
    with connect_to_database() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT count(*) FROM document_departments dd
            JOIN documents d ON d.document_id = dd.document_id AND d.company_id = dd.company_id
            WHERE dd.department_id = %(department_id)s AND dd.company_id = %(company_id)s
              AND d.status <> 'deleted'
              AND NOT EXISTS (SELECT 1 FROM document_departments other
                              WHERE other.document_id = dd.document_id AND other.department_id <> dd.department_id)
            """,
            {"company_id": company_id, "department_id": department_id},
        )
        orphaned = cur.fetchone()[0]
        cur.execute("DELETE FROM departments WHERE company_id = %s AND department_id = %s",
                    (company_id, department_id))
        if cur.rowcount == 0:
            return None
    return {"deleted": True, "documents_admin_only": orphaned}


def unknown_departments(company_id: str, department_ids) -> set[str]:
    """The ids in ``department_ids`` that aren't departments of the company."""
    wanted = {str(d) for d in department_ids}
    if not wanted:
        return set()
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT department_id::text FROM departments WHERE company_id = %s AND department_id = ANY(%s::uuid[])",
                    (company_id, list(wanted)))
        return wanted - {row[0] for row in cur.fetchall()}


# -- people ---------------------------------------------------------------------------------------

def member_departments(company_id: str) -> dict[str, list[str]]:
    """Each member's department ids, for the people list."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT ud.user_id::text, array_agg(ud.department_id::text ORDER BY lower(d.name))
            FROM user_departments ud
            JOIN departments d ON d.department_id = ud.department_id AND d.company_id = %s
            JOIN users u ON u.user_id = ud.user_id AND u.company_id = d.company_id
            GROUP BY ud.user_id
            """,
            (company_id,),
        )
        return {user_id: list(ids) for user_id, ids in cur.fetchall()}


def set_member_departments(company_id: str, user_id: str, department_ids) -> list[str] | None:
    """Replaces the member's departments. None when the person isn't in the company. Unknown ids
    must be refused beforehand (unknown_departments); any left are skipped here."""
    ids = sorted({str(d) for d in department_ids})
    with connect_to_database() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM users WHERE user_id = %s AND company_id = %s FOR UPDATE", (user_id, company_id))
        if cur.fetchone() is None:
            return None
        cur.execute("DELETE FROM user_departments WHERE user_id = %s", (user_id,))
        if ids:
            cur.execute(
                """INSERT INTO user_departments (user_id, department_id, company_id)
                   SELECT %s, department_id, company_id FROM departments
                   WHERE company_id = %s AND department_id = ANY(%s::uuid[])""",
                (user_id, company_id, ids),
            )
        cur.execute(
            """SELECT ud.department_id::text FROM user_departments ud
               JOIN departments d ON d.department_id = ud.department_id
               WHERE ud.user_id = %s ORDER BY lower(d.name)""",
            (user_id,),
        )
        return [row[0] for row in cur.fetchall()]


def join_invitation_departments(token_hash: str, user_id: str) -> int:
    """Puts a person who just accepted an invitation in the departments it named (those that still
    exist in the invitation's company). Returns how many."""
    with connect_to_database() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO user_departments (user_id, department_id, company_id)
            SELECT u.user_id, d.department_id, d.company_id
            FROM invitations i
            JOIN users u ON u.user_id = %s AND u.company_id = i.company_id
            JOIN departments d ON d.company_id = i.company_id AND d.department_id = ANY(i.department_ids)
            WHERE i.token_hash = %s
            ON CONFLICT DO NOTHING
            """,
            (user_id, token_hash),
        )
        return cur.rowcount


# -- documents ------------------------------------------------------------------------------------

def set_document_access(company_id: str, document_id: str, restricted: bool, department_ids) -> dict | None:
    """Sets who can see a live document: everyone (``restricted`` False, departments cleared) or only
    the given departments (none: admins and HR only). None when it isn't the company's live document.
    Unknown ids must be refused beforehand."""
    ids = sorted({str(d) for d in department_ids}) if restricted else []
    with connect_to_database() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE documents SET restricted = %s, updated_at = NOW()
               WHERE document_id = %s AND company_id = %s AND status <> 'deleted'""",
            (bool(restricted), document_id, company_id),
        )
        if cur.rowcount == 0:
            return None
        cur.execute("DELETE FROM document_departments WHERE document_id = %s", (document_id,))
        if ids:
            cur.execute(
                """INSERT INTO document_departments (document_id, department_id, company_id)
                   SELECT %s, department_id, company_id FROM departments
                   WHERE company_id = %s AND department_id = ANY(%s::uuid[])""",
                (document_id, company_id, ids),
            )
        cur.execute("SELECT department_id::text FROM document_departments WHERE document_id = %s ORDER BY 1",
                    (document_id,))
        return {"document_id": document_id, "restricted": bool(restricted),
                "department_ids": [row[0] for row in cur.fetchall()]}


def document_access(company_id: str, user_id: str) -> tuple[list[str], list[str]]:
    """For an employee: (ready documents of the company they may get answers from, the company's
    restricted documents they may not). Admins and HR see everything and don't call this.

    An employee sees a document that isn't restricted, or one restricted to a department they are
    in. Archived and deleted documents are never visible."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT d.document_id::text, d.status = 'ready' AND (
                       NOT d.restricted
                       OR EXISTS (SELECT 1 FROM document_departments dd
                                  JOIN user_departments ud
                                    ON ud.department_id = dd.department_id AND ud.user_id = %(user_id)s
                                  WHERE dd.document_id = d.document_id AND dd.company_id = d.company_id)
                   ) AS visible
            FROM documents d
            WHERE d.company_id = %(company_id)s AND (d.status = 'ready' OR d.restricted)
            """,
            {"company_id": company_id, "user_id": user_id},
        )
        visible, hidden = [], []
        for document_id, is_visible in cur.fetchall():
            (visible if is_visible else hidden).append(document_id)
    return visible, hidden
