"""HR requests: questions employees send to their company's HR (migration 006_hr_requests.sql).

Every query filters on the company, and the employee-facing ones also on the asker, both taken
from the signed-in user by the caller. A request id from another company is simply not found.
"""
from enum import Enum

from psycopg2.extras import RealDictCursor

from app.database.db_connection import connect_to_database


class HandleOutcome(Enum):
    DONE = "done"
    NOT_FOUND = "not_found"
    NOT_OPEN = "not_open"


_REQUEST_COLUMNS = """
    r.request_id, r.conversation_id, r.question, r.status, r.hr_reply, r.created_at, r.handled_at
"""

# The assistant's answer to the linked chat turn, only when that turn belongs to the same asker in
# the same company: a request can't pull in someone else's conversation by naming its id.
_LINKED_TURN = """
    LEFT JOIN conversations c
      ON c.conversation_id = r.conversation_id
     AND c.user_id = r.user_id
     AND c.company_id = r.company_id
"""


def _rows(cur) -> list[dict]:
    return [dict(row) for row in cur.fetchall()]


def create_request(company_id: str, user_id: str, question: str, conversation_id: str | None) -> tuple[dict, bool]:
    """File a request. Returns (request, created). Filing the same chat turn again returns the
    existing request with created=False instead of a duplicate."""
    with connect_to_database() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"""
            INSERT INTO hr_requests AS r (company_id, user_id, question, conversation_id)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (conversation_id) WHERE conversation_id IS NOT NULL DO NOTHING
            RETURNING {_REQUEST_COLUMNS}
        """, (company_id, user_id, question, conversation_id))
        row = cur.fetchone()
        if row is not None:
            conn.commit()
            return dict(row), True
        cur.execute(f"""
            SELECT {_REQUEST_COLUMNS} FROM hr_requests r
            WHERE r.conversation_id = %s AND r.user_id = %s AND r.company_id = %s
        """, (conversation_id, user_id, company_id))
        row = cur.fetchone()
        conn.commit()
        if row is None:
            # The turn was filed by someone else: ids are random server-side UUIDs, so this
            # only happens when a client sends an id it wasn't given.
            raise PermissionError("conversation belongs to another request")
        return dict(row), False


def list_for_asker(company_id: str, user_id: str, limit: int = 100) -> list[dict]:
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"""
            SELECT {_REQUEST_COLUMNS}
            FROM hr_requests r
            WHERE r.company_id = %s AND r.user_id = %s
            ORDER BY r.created_at DESC
            LIMIT %s
        """, (company_id, user_id, limit))
        return _rows(cur)


def list_for_company(company_id: str, status: str | None = None, limit: int = 200) -> list[dict]:
    """The HR queue: newest first, with the asker, the assistant's answer and who handled it."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"""
            SELECT {_REQUEST_COLUMNS},
                   asker.user_id AS asker_id, asker.full_name AS asker_name, asker.email AS asker_email,
                   handler.full_name AS handled_by_name,
                   c.answer AS assistant_answer, c.confidence AS assistant_confidence,
                   -- The approved answer HR made from this reply, if any (migration 011).
                   (SELECT aa.answer_id::text FROM approved_answers aa
                    WHERE aa.company_id = r.company_id AND aa.source_request_id = r.request_id
                    ORDER BY aa.created_at LIMIT 1) AS approved_answer_id
            FROM hr_requests r
            JOIN users asker ON asker.user_id = r.user_id AND asker.company_id = r.company_id
            LEFT JOIN users handler ON handler.user_id = r.handled_by
            {_LINKED_TURN}
            WHERE r.company_id = %s
              AND (%s::text IS NULL OR r.status = %s::text)
            ORDER BY (r.status = 'open') DESC, r.created_at DESC
            LIMIT %s
        """, (company_id, status, status, limit))
        return _rows(cur)


def count_open(company_id: str) -> int:
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM hr_requests WHERE company_id = %s AND status = 'open'", (company_id,))
        return int(cur.fetchone()[0])


def handle_request(request_id: str, company_id: str, handled_by: str, reply: str | None) -> tuple[HandleOutcome, dict | None]:
    """Answer an open request (``reply`` given) or close it without a reply (``reply`` None)."""
    status = "answered" if reply is not None else "closed"
    with connect_to_database() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"""
            UPDATE hr_requests r
            SET status = %s, hr_reply = %s, handled_by = %s, handled_at = NOW()
            WHERE r.request_id = %s AND r.company_id = %s AND r.status = 'open'
            RETURNING {_REQUEST_COLUMNS}
        """, (status, reply, handled_by, request_id, company_id))
        row = cur.fetchone()
        if row is not None:
            conn.commit()
            return HandleOutcome.DONE, dict(row)
        cur.execute("SELECT status FROM hr_requests WHERE request_id = %s AND company_id = %s",
                    (request_id, company_id))
        exists = cur.fetchone()
        conn.commit()
        return (HandleOutcome.NOT_OPEN if exists else HandleOutcome.NOT_FOUND), None
