"""Missing-policy suggestions: questions the analysis flagged as ``missing_document``, grouped by
topic, minus those asked before the topic was marked as handled (migration 009)."""
from datetime import datetime

from psycopg2.extras import RealDictCursor

from app.database.db_connection import connect_to_database

SAMPLES_PER_TOPIC = 5

# A question counts as open for its topic when the topic was never marked handled, or it was asked
# after the mark.
_OPEN = "(r.handled_at IS NULL OR c.created_at > r.handled_at)"

_GAPS_SQL = f"""
    SELECT ca.topic,
           count(*) FILTER (WHERE {_OPEN})                     AS questions,
           count(DISTINCT c.user_id) FILTER (WHERE {_OPEN})   AS people,
           min(c.created_at) FILTER (WHERE {_OPEN})           AS first_asked,
           max(c.created_at) FILTER (WHERE {_OPEN})           AS last_asked,
           count(*)                                           AS all_questions,
           r.handled_at,
           handler.full_name                                  AS handled_by
    FROM conversation_analysis ca
    JOIN conversations c ON c.conversation_id = ca.conversation_id
    LEFT JOIN policy_gap_reviews r ON r.company_id = c.company_id AND r.topic = ca.topic
    LEFT JOIN users handler ON handler.user_id = r.handled_by
    WHERE c.company_id = %(company_id)s
      AND ca.missing_document = TRUE
      AND (%(since)s::timestamptz IS NULL OR c.created_at >= %(since)s::timestamptz)
      AND (%(until)s::timestamptz IS NULL OR c.created_at < %(until)s::timestamptz)
    GROUP BY ca.topic, r.handled_at, handler.full_name
    ORDER BY questions DESC, last_asked DESC NULLS LAST, ca.topic
"""

# The newest open questions per topic, each wording once (case and surrounding spaces ignored).
_SAMPLES_SQL = f"""
    SELECT topic, conversation_id, question, asked_at
    FROM (
        SELECT topic, conversation_id, question, asked_at,
               row_number() OVER (PARTITION BY topic ORDER BY asked_at DESC) AS n
        FROM (
            SELECT DISTINCT ON (ca.topic, lower(btrim(c.question)))
                   ca.topic, c.conversation_id::text, c.question, c.created_at AS asked_at
            FROM conversation_analysis ca
            JOIN conversations c ON c.conversation_id = ca.conversation_id
            LEFT JOIN policy_gap_reviews r ON r.company_id = c.company_id AND r.topic = ca.topic
            WHERE c.company_id = %(company_id)s
              AND ca.missing_document = TRUE
              AND (%(since)s::timestamptz IS NULL OR c.created_at >= %(since)s::timestamptz)
              AND (%(until)s::timestamptz IS NULL OR c.created_at < %(until)s::timestamptz)
              AND {_OPEN}
            ORDER BY ca.topic, lower(btrim(c.question)), c.created_at DESC
        ) distinct_questions
    ) ranked
    WHERE n <= %(samples)s
    ORDER BY topic, asked_at DESC
"""


def policy_gaps(company_id: str, since: datetime | None = None, samples: int = SAMPLES_PER_TOPIC,
                until: datetime | None = None) -> dict:
    """{"gaps": topics with open questions, most asked first, each with its newest questions;
        "handled": topics marked handled with no question since}. Only questions asked from ``since``
    (inclusive) to ``until`` (exclusive) count; None leaves that end open."""
    params = {"company_id": company_id, "since": since, "until": until, "samples": samples}
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(_GAPS_SQL, params)
        groups = cur.fetchall()
        cur.execute(_SAMPLES_SQL, params)
        sample_rows = cur.fetchall()

    by_topic: dict[str, list[dict]] = {}
    for row in sample_rows:
        by_topic.setdefault(row["topic"], []).append(
            {"conversation_id": row["conversation_id"], "question": row["question"], "asked_at": row["asked_at"]}
        )
    gaps, handled = [], []
    for g in groups:
        if g["questions"]:
            gaps.append({
                "topic": g["topic"],
                "questions": g["questions"],
                "people": g["people"],
                "first_asked": g["first_asked"],
                "last_asked": g["last_asked"],
                "handled_at": g["handled_at"],  # set when new questions came in after a mark
                "handled_by": g["handled_by"],
                "samples": by_topic.get(g["topic"], []),
            })
        else:
            handled.append({
                "topic": g["topic"],
                "questions": g["all_questions"],
                "handled_at": g["handled_at"],
                "handled_by": g["handled_by"],
            })
    handled.sort(key=lambda h: h["handled_at"], reverse=True)
    return {"gaps": gaps, "handled": handled}


def mark_handled(company_id: str, topic: str, user_id: str) -> datetime:
    """Marks the topic handled now (again, if it already was); returns the time of the mark."""
    with connect_to_database() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO policy_gap_reviews (company_id, topic, handled_by)
            VALUES (%s, %s, %s)
            ON CONFLICT (company_id, topic) DO UPDATE SET handled_at = now(), handled_by = EXCLUDED.handled_by
            RETURNING handled_at;
            """,
            (company_id, topic, user_id),
        )
        return cur.fetchone()[0]


def reopen(company_id: str, topic: str) -> bool:
    """Removes the topic's handled mark; False when it had none."""
    with connect_to_database() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM policy_gap_reviews WHERE company_id = %s AND topic = %s;", (company_id, topic))
        return cur.rowcount > 0
