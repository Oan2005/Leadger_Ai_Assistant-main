"""Weekly HR report and document review reminders (migration 010): each person's email settings, the
company's report schedule, who receives what, the numbers in the report, documents due for review,
and the scheduled_emails claims that make each email go out once."""
from datetime import date, datetime, timedelta

from psycopg2.extras import RealDictCursor

from app.database.crud.conversation_analysis_crud import QUESTIONS_ONLY
from app.database.db_connection import connect_to_database

# What a person gets before they change anything (no notification_settings row).
DEFAULT_SETTINGS = {"language": "en", "weekly_report": True, "review_reminders": True}
SETTINGS = tuple(DEFAULT_SETTINGS)

WEEKLY_REPORT = "weekly_report"
REVIEW_REMINDER = "review_reminder"

# Who receives each kind: the weekly report goes to admins and HR, review reminders to admins
# (only they manage documents). Each person can turn either off.
_RECIPIENT_FILTER = {
    WEEKLY_REPORT: "u.role IN ('admin', 'hr') AND coalesce(s.weekly_report, TRUE)",
    REVIEW_REMINDER: "u.role = 'admin' AND coalesce(s.review_reminders, TRUE)",
}

# A failed send is retried on the scheduler's next passes, up to this many attempts in all.
MAX_ATTEMPTS = 3
# A claim still "sending" after this long belongs to a process that stopped mid-send.
STALE_CLAIM = timedelta(minutes=30)

# Reminders: once when a document is this many days from its review date, once when it's reached.
DUE_SOON_DAYS = 30


# -- settings -------------------------------------------------------------------------------------

def get_user_settings(user_id: str) -> dict:
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT language, weekly_report, review_reminders FROM notification_settings WHERE user_id = %s",
                    (user_id,))
        row = cur.fetchone()
    return dict(row) if row else dict(DEFAULT_SETTINGS)


def save_user_settings(user_id: str, changes: dict) -> dict:
    """Applies the given settings (keys from SETTINGS; None leaves one unchanged) and returns them all."""
    params = {"user_id": user_id, **{key: changes.get(key) for key in SETTINGS}}
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            INSERT INTO notification_settings (user_id, language, weekly_report, review_reminders)
            VALUES (%(user_id)s, coalesce(%(language)s, 'en'), coalesce(%(weekly_report)s, TRUE),
                    coalesce(%(review_reminders)s, TRUE))
            ON CONFLICT (user_id) DO UPDATE SET
                language         = coalesce(%(language)s, notification_settings.language),
                weekly_report    = coalesce(%(weekly_report)s, notification_settings.weekly_report),
                review_reminders = coalesce(%(review_reminders)s, notification_settings.review_reminders),
                updated_at       = now()
            RETURNING language, weekly_report, review_reminders
            """,
            params,
        )
        return dict(cur.fetchone())


def get_company(company_id: str) -> dict | None:
    """The company's name, plan and report schedule."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT company_id::text, company_name, plan, report_day, timezone FROM companies WHERE company_id = %s",
            (company_id,),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def save_report_schedule(company_id: str, report_day: int, timezone_name: str | None) -> dict | None:
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            UPDATE companies SET report_day = %s, timezone = %s WHERE company_id = %s
            RETURNING company_id::text, company_name, plan, report_day, timezone
            """,
            (report_day, timezone_name, company_id),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def companies_on_plans(plan_keys: list[str]) -> list[dict]:
    if not plan_keys:
        return []
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT company_id::text, company_name, plan, report_day, timezone
            FROM companies WHERE plan = ANY(%s) ORDER BY created_at, company_id
            """,
            (list(plan_keys),),
        )
        return [dict(row) for row in cur.fetchall()]


def recipients(company_id: str, kind: str) -> list[dict]:
    """The people who receive ``kind`` emails, with the language to write to each in."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT u.user_id::text, u.email, u.full_name, u.role, coalesce(s.language, 'en') AS language
            FROM users u
            LEFT JOIN notification_settings s ON s.user_id = u.user_id
            WHERE u.company_id = %s AND {_RECIPIENT_FILTER[kind]}
              AND coalesce(btrim(u.email), '') <> ''
            ORDER BY u.role, u.full_name, u.email
            """,
            (company_id,),
        )
        return [dict(row) for row in cur.fetchall()]


# -- claims ---------------------------------------------------------------------------------------

def claim(company_id: str, kind: str, period: date) -> bool:
    """Takes the right to send ``kind`` for ``period``. False when it was sent or skipped already, is
    being sent by another process, or failed MAX_ATTEMPTS times."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO scheduled_emails (company_id, kind, period, status)
            VALUES (%(company_id)s, %(kind)s, %(period)s, 'sending')
            ON CONFLICT (company_id, kind, period) DO UPDATE
                SET status = 'sending', attempts = scheduled_emails.attempts + 1, error = NULL, updated_at = now()
                WHERE (scheduled_emails.status = 'failed' AND scheduled_emails.attempts < %(max_attempts)s)
                   OR (scheduled_emails.status = 'sending' AND scheduled_emails.updated_at < now() - %(stale)s)
            RETURNING attempts
            """,
            {"company_id": company_id, "kind": kind, "period": period, "max_attempts": MAX_ATTEMPTS,
             "stale": STALE_CLAIM},
        )
        return cur.fetchone() is not None


def finish(company_id: str, kind: str, period: date, status: str, recipients_sent: int = 0,
           error: str | None = None) -> None:
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE scheduled_emails SET status = %s, recipients = %s, error = %s, updated_at = now()
            WHERE company_id = %s AND kind = %s AND period = %s
            """,
            (status, recipients_sent, (error or None) and error[:1000], company_id, kind, period),
        )


# -- the weekly report's numbers ------------------------------------------------------------------

def weekly_numbers(company_id: str, start: datetime, end: datetime) -> dict:
    """Questions from ``start`` to ``end`` (exclusive), with the week before for comparison, the most
    asked topics, and HR requests still waiting for a reply."""
    params = {"company_id": company_id, "start": start, "end": end, "previous": start - (end - start)}
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT count(*) FILTER (WHERE c.created_at >= %(start)s)                               AS questions,
                   count(*) FILTER (WHERE c.created_at < %(start)s)                                AS previous_questions,
                   count(DISTINCT c.user_id) FILTER (WHERE c.created_at >= %(start)s)              AS people,
                   count(*) FILTER (WHERE c.created_at >= %(start)s AND ca.resolved = FALSE)       AS unresolved,
                   count(*) FILTER (WHERE c.created_at >= %(start)s AND ca.needs_hr_review = TRUE) AS hr_review
            FROM conversations c
            LEFT JOIN conversation_analysis ca ON ca.conversation_id = c.conversation_id
            WHERE c.company_id = %(company_id)s AND c.created_at >= %(previous)s AND c.created_at < %(end)s
              AND {QUESTIONS_ONLY}
            """,
            params,
        )
        numbers = dict(cur.fetchone())
        cur.execute(
            f"""
            SELECT ca.topic, count(*) AS questions
            FROM conversations c
            JOIN conversation_analysis ca ON ca.conversation_id = c.conversation_id
            WHERE c.company_id = %(company_id)s AND c.created_at >= %(start)s AND c.created_at < %(end)s
              AND ca.topic IS NOT NULL AND {QUESTIONS_ONLY}
            GROUP BY ca.topic
            ORDER BY questions DESC, ca.topic
            LIMIT 5
            """,
            params,
        )
        numbers["topics"] = [dict(row) for row in cur.fetchall()]
        cur.execute(
            """
            SELECT count(*) AS open_requests, min(created_at) AS oldest_open_request
            FROM hr_requests WHERE company_id = %(company_id)s AND status = 'open'
            """,
            params,
        )
        numbers.update(cur.fetchone())
    return numbers


# -- document reviews -----------------------------------------------------------------------------

def documents_for_review(company_id: str, today: date, within_days: int = DUE_SOON_DAYS) -> list[dict]:
    """The company's active documents whose review date is reached or within ``within_days``,
    soonest first. Archived documents are left out: they don't inform answers."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT document_id::text, filename, review_by, review_notice
            FROM documents
            WHERE company_id = %s AND status = 'ready' AND review_by IS NOT NULL AND review_by <= %s
            ORDER BY review_by, lower(filename)
            """,
            (company_id, today + timedelta(days=within_days)),
        )
        return [dict(row) for row in cur.fetchall()]


def notice_stage(review_by: date, sent: str | None, today: date, within_days: int = DUE_SOON_DAYS) -> str | None:
    """The reminder a document needs today, if any: "overdue" once its review date is reached,
    "due_soon" once it's within ``within_days``, each only once (``sent`` is the last one sent)."""
    if review_by <= today:
        return "overdue" if sent != "overdue" else None
    if review_by <= today + timedelta(days=within_days):
        return "due_soon" if sent is None else None
    return None


def record_notices(company_id: str, notices: list[tuple[dict, str]]) -> None:
    """Remembers the reminders sent, unless the document's date changed meanwhile (then the new
    date gets its own reminders)."""
    with connect_to_database() as conn, conn.cursor() as cur:
        for document, stage in notices:
            cur.execute(
                """
                UPDATE documents SET review_notice = %s
                WHERE company_id = %s AND document_id = %s AND review_by = %s
                """,
                (stage, company_id, document["document_id"], document["review_by"]),
            )


_REVIEW_COLUMNS = """
    d.document_id::text, d.review_by, d.reviewed_at,
    (SELECT full_name FROM users WHERE user_id = d.reviewed_by) AS reviewed_by
"""


def set_review_date(company_id: str, document_id: str, review_by: date | None) -> dict | None:
    """Changes (or clears, with None) a document's review date. None when there's no such document."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            UPDATE documents d SET review_by = %s, review_notice = NULL, updated_at = now()
            WHERE d.company_id = %s AND d.document_id = %s AND d.status <> 'deleted'
            RETURNING {_REVIEW_COLUMNS}
            """,
            (review_by, company_id, document_id),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def mark_reviewed(company_id: str, document_id: str, user_id: str, next_review: date | None) -> dict | None:
    """Records that ``user_id`` reviewed the document now, with its next review date."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            UPDATE documents d
            SET reviewed_at = now(), reviewed_by = %s, review_by = %s, review_notice = NULL, updated_at = now()
            WHERE d.company_id = %s AND d.document_id = %s AND d.status <> 'deleted'
            RETURNING {_REVIEW_COLUMNS}
            """,
            (user_id, next_review, company_id, document_id),
        )
        row = cur.fetchone()
    return dict(row) if row else None
