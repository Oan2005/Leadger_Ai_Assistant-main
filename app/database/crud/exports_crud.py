"""Rows for the CSV exports (app/routes/exports_route.py). Each returns tuples in its column order."""
from datetime import datetime

from app.database.crud.conversation_analysis_crud import QUESTIONS_ONLY
from app.database.db_connection import connect_to_database

MAX_ROWS = 50_000

QUESTION_FILTERS = {
    "all": "TRUE",
    # The same conditions as the Flagged questions page (dashboard_analysis_crud.get_flagged_questions).
    "flagged": "(ca.resolved = FALSE OR ca.needs_hr_review = TRUE)",
    "missing": "ca.missing_document = TRUE",
}


def _since(since: datetime | None) -> dict:
    return {"since": since}


def questions(company_id: str, since: datetime | None = None, which: str = "all") -> list[tuple]:
    """Asked at, employee, role, question, answer, confidence, topic, department, sentiment,
    resolved, needs HR review, missing document, from the answer cache. Newest first, small talk left out."""
    condition = QUESTION_FILTERS[which]  # a fixed string from the dict above, never request text
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT c.created_at, u.full_name, u.role, c.question, c.answer, c.confidence,
                   ca.topic, ca.department, ca.sentiment, ca.resolved, ca.needs_hr_review,
                   ca.missing_document, c.cached
            FROM conversations c
            LEFT JOIN users u ON u.user_id = c.user_id AND u.company_id = c.company_id
            LEFT JOIN conversation_analysis ca ON ca.conversation_id = c.conversation_id
            WHERE c.company_id = %(company_id)s
              AND (%(since)s::timestamptz IS NULL OR c.created_at >= %(since)s::timestamptz)
              AND {condition} AND {QUESTIONS_ONLY}
            ORDER BY c.created_at DESC
            LIMIT %(limit)s
            """,
            {"company_id": company_id, "limit": MAX_ROWS, **_since(since)},
        )
        return cur.fetchall()


def hr_requests(company_id: str, since: datetime | None = None) -> list[tuple]:
    """Asked at, employee, email, question, status, HR reply, handled by, handled at. Newest first."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT r.created_at, asker.full_name, asker.email, r.question, r.status, r.hr_reply,
                   handler.full_name, r.handled_at
            FROM hr_requests r
            JOIN users asker ON asker.user_id = r.user_id
            LEFT JOIN users handler ON handler.user_id = r.handled_by
            WHERE r.company_id = %(company_id)s
              AND (%(since)s::timestamptz IS NULL OR r.created_at >= %(since)s::timestamptz)
            ORDER BY r.created_at DESC
            LIMIT %(limit)s
            """,
            {"company_id": company_id, "limit": MAX_ROWS, **_since(since)},
        )
        return cur.fetchall()


def people(company_id: str) -> list[tuple]:
    """Name, email, phone, role, joined. Oldest member first."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT full_name, email, phone, role, created_at
            FROM users WHERE company_id = %s
            ORDER BY created_at NULLS FIRST, full_name
            """,
            (company_id,),
        )
        return cur.fetchall()
