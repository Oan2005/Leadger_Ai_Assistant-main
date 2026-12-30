from datetime import datetime

from app.database.crud.conversation_analysis_crud import QUESTIONS_ONLY
from app.database.db_connection import connect_to_database

# Optional period: only conversations from ``since`` on (None: all time).
_SINCE = "(%(since)s::timestamptz IS NULL OR c.created_at >= %(since)s::timestamptz)"


def get_company_analytics(company_id: str, since: datetime | None = None) -> dict:
    """Return all analytics for a company in a single database connection. Greetings and other small
    talk are not questions, so no figure includes them."""
    params = {"company_id": company_id, "since": since}

    with connect_to_database() as con:
        with con.cursor() as cur:

            # --- Overview stats (single pass over conversations) ---
            cur.execute(
                """
                SELECT
                    COUNT(DISTINCT c.user_id)                              AS active_users,
                    COUNT(c.conversation_id)                               AS total_questions,
                    AVG(c.confidence)                                      AS avg_confidence,
                    ROUND(AVG(c.response_time_ms)::numeric, 2)             AS avg_response_time_ms,
                    COUNT(ca.conversation_id) FILTER (WHERE ca.resolved = FALSE)         AS unresolved_questions,
                    COUNT(ca.conversation_id) FILTER (WHERE ca.needs_hr_review = TRUE)   AS hr_reviews
                FROM conversations c
                LEFT JOIN conversation_analysis ca
                    ON ca.conversation_id = c.conversation_id
                WHERE c.company_id = %(company_id)s AND {since} AND {questions};
                """.format(since=_SINCE, questions=QUESTIONS_ONLY),
                params,
            )
            row = cur.fetchone()
            (
                active_users,
                total_questions,
                avg_confidence,
                avg_response_time_ms,
                unresolved_questions,
                hr_reviews,
            ) = row if row else (0, 0, None, None, 0, 0)

            # --- Sentiment distribution ---
            cur.execute(
                """
                SELECT ca.sentiment, COUNT(*)
                FROM conversation_analysis ca
                JOIN conversations c ON ca.conversation_id = c.conversation_id
                WHERE c.company_id = %(company_id)s AND {since} AND {questions}
                GROUP BY ca.sentiment;
                """.format(since=_SINCE, questions=QUESTIONS_ONLY),
                params,
            )
            sentiment_distribution = [
                {"sentiment": s, "count": cnt} for s, cnt in cur.fetchall()
            ]

            # --- Topics ---
            cur.execute(
                """
                SELECT ca.topic, COUNT(*)
                FROM conversation_analysis ca
                JOIN conversations c ON ca.conversation_id = c.conversation_id
                WHERE c.company_id = %(company_id)s AND {since} AND {questions}
                GROUP BY ca.topic;
                """.format(since=_SINCE, questions=QUESTIONS_ONLY),
                params,
            )
            topics = [{"topic": t, "count": cnt} for t, cnt in cur.fetchall()]

            # --- Questions over time ---
            cur.execute(
                """
                SELECT DATE(c.created_at) AS date, COUNT(*) AS question_count
                FROM conversations c
                LEFT JOIN conversation_analysis ca ON ca.conversation_id = c.conversation_id
                WHERE c.company_id = %(company_id)s AND {since} AND {questions}
                GROUP BY DATE(c.created_at)
                ORDER BY date;
                """.format(since=_SINCE, questions=QUESTIONS_ONLY),
                params,
            )
            questions_over_time = [
                {"date": d, "questions": q} for d, q in cur.fetchall()
            ]

    return {
        "overview": {
            "active_users": active_users or 0,
            "total_questions": total_questions or 0,
            "avg_confidence": avg_confidence,
            "avg_response_time_ms": avg_response_time_ms,
            "unresolved_questions": unresolved_questions or 0,
            "hr_reviews": hr_reviews or 0,
        },
        "sentiment_distribution": sentiment_distribution,
        "topics": topics,
        "questions_over_time": questions_over_time,
    }


# --- Individual helpers kept for any direct callers ---

def get_active_users(company_id: str):
    with connect_to_database() as con:
        with con.cursor() as cur:
            cur.execute(
                "SELECT COUNT(DISTINCT user_id) FROM conversations WHERE company_id = %s;",
                (company_id,),
            )
            row = cur.fetchone()
            return row[0] if row else 0


def get_total_questions(company_id: str):
    with connect_to_database() as con:
        with con.cursor() as cur:
            cur.execute(
                "SELECT COUNT(conversation_id) FROM conversations WHERE company_id = %s;",
                (company_id,),
            )
            return cur.fetchone()[0]


def get_avg_confidence(company_id: str):
    with connect_to_database() as con:
        with con.cursor() as cur:
            cur.execute(
                "SELECT AVG(confidence) FROM conversations WHERE company_id = %s;",
                (company_id,),
            )
            return cur.fetchone()[0]


def get_avg_response_time(company_id: str):
    with connect_to_database() as con:
        with con.cursor() as cur:
            cur.execute(
                "SELECT AVG(response_time_ms) FROM conversations WHERE company_id = %s;",
                (company_id,),
            )
            val = cur.fetchone()[0]
            return round(val, 2) if val is not None else None


def get_unresolved_questions(company_id: str):
    with connect_to_database() as con:
        with con.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*)
                FROM conversation_analysis ca
                JOIN conversations c ON ca.conversation_id = c.conversation_id
                WHERE c.company_id = %s AND ca.resolved = FALSE;
                """,
                (company_id,),
            )
            return cur.fetchone()[0]


def get_hr_reviews(company_id: str):
    with connect_to_database() as con:
        with con.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*)
                FROM conversation_analysis ca
                JOIN conversations c ON ca.conversation_id = c.conversation_id
                WHERE c.company_id = %s AND ca.needs_hr_review = TRUE;
                """,
                (company_id,),
            )
            return cur.fetchone()[0]


def get_sentiment_distribution(company_id: str):
    with connect_to_database() as con:
        with con.cursor() as cur:
            cur.execute(
                """
                SELECT ca.sentiment, COUNT(*)
                FROM conversation_analysis ca
                JOIN conversations c ON ca.conversation_id = c.conversation_id
                WHERE c.company_id = %s
                GROUP BY ca.sentiment;
                """,
                (company_id,),
            )
            return [{"sentiment": s, "count": cnt} for s, cnt in cur.fetchall()]


def get_topics(company_id: str):
    with connect_to_database() as con:
        with con.cursor() as cur:
            cur.execute(
                """
                SELECT ca.topic, COUNT(*)
                FROM conversation_analysis ca
                JOIN conversations c ON ca.conversation_id = c.conversation_id
                WHERE c.company_id = %s
                GROUP BY ca.topic;
                """,
                (company_id,),
            )
            return [{"topic": t, "count": cnt} for t, cnt in cur.fetchall()]


def get_questions_overtime(company_id: str):
    with connect_to_database() as con:
        with con.cursor() as cur:
            cur.execute(
                """
                SELECT DATE(created_at) AS date, COUNT(*) AS question_count
                FROM conversations
                WHERE company_id = %s
                GROUP BY DATE(created_at)
                ORDER BY date;
                """,
                (company_id,),
            )
            return [{"date": d, "questions": q} for d, q in cur.fetchall()]

