from app.database.db_connection import connect_to_database
from app.database.crud.analysis_crud import get_company_analytics
from app.database.crud.conversation_analysis_crud import QUESTIONS_ONLY


FLAGGED_LIMIT = 200


def get_flagged_questions(company_id: str) -> dict:
    """The questions behind the dashboard's "unresolved" and "flagged for HR review" counts, newest
    first (same conditions as get_company_analytics)."""
    with connect_to_database(autocommit=True) as con:
        with con.cursor() as cur:
            cur.execute(
                f"""
                SELECT
                    c.conversation_id,
                    u.full_name,
                    u.role,
                    ca.topic,
                    c.created_at,
                    c.question,
                    c.answer,
                    c.confidence,
                    ca.resolved,
                    ca.needs_hr_review,
                    ca.missing_document,
                    -- The approved answer HR wrote from this question, if any (migration 011).
                    (SELECT aa.answer_id FROM approved_answers aa
                     WHERE aa.company_id = c.company_id AND aa.source_conversation_id = c.conversation_id
                     ORDER BY aa.created_at LIMIT 1) AS approved_answer_id
                FROM conversation_analysis ca
                JOIN conversations c ON c.conversation_id = ca.conversation_id
                LEFT JOIN users u ON u.user_id = c.user_id AND u.company_id = c.company_id
                WHERE c.company_id = %s AND {QUESTIONS_ONLY}
                  AND (ca.resolved = FALSE OR ca.needs_hr_review = TRUE)
                ORDER BY c.created_at DESC
                LIMIT %s;
                """,
                (company_id, FLAGGED_LIMIT),
            )
            rows = cur.fetchall()
    return {
        "limit": FLAGGED_LIMIT,
        "questions": [
            {
                "conversation_id": str(conv_id),
                "employee": full_name,
                "role": role,
                "topic": topic,
                "created_at": created_at,
                "question": question,
                "answer": answer,
                "confidence": confidence,
                "unresolved": resolved is False,
                "needs_hr_review": needs_hr_review is True,
                "missing_document": missing_document,
                "approved_answer_id": str(approved_answer_id) if approved_answer_id else None,
            }
            for (conv_id, full_name, role, topic, created_at, question, answer, confidence,
                 resolved, needs_hr_review, missing_document, approved_answer_id) in rows
        ],
    }


RECENT_LIMIT = 10


def recent_questions(company_id: str, topic: str | None = None) -> list[dict]:
    """The company's newest questions with the assistant's answers, on one topic or on all of them.
    LEFT JOIN: a question is listed (without a topic) as soon as it is stored, before its background
    analysis lands."""
    with connect_to_database(autocommit=True) as con:
        with con.cursor() as cur:
            cur.execute(
                f"""
                SELECT
                    c.conversation_id,
                    u.full_name,
                    u.role,
                    ca.topic,
                    c.created_at,
                    c.question,
                    c.answer,
                    c.confidence
                FROM conversations c
                JOIN users u ON c.user_id = u.user_id AND u.company_id = c.company_id
                LEFT JOIN conversation_analysis ca ON c.conversation_id = ca.conversation_id
                WHERE c.company_id = %(company_id)s AND {QUESTIONS_ONLY}
                  AND (%(topic)s::text IS NULL OR ca.topic = %(topic)s)
                ORDER BY c.created_at DESC
                LIMIT %(limit)s;
                """,
                {"company_id": company_id, "topic": topic, "limit": RECENT_LIMIT},
            )
            rows = cur.fetchall()
    return [
        {
            "conversation_id": str(conv_id),
            "employee": full_name,
            "role": role,
            "topic": topic,
            "created_at": created_at,
            "question": question,
            "answer": answer,
            "confidence": confidence,
        }
        for conv_id, full_name, role, topic, created_at, question, answer, confidence in rows
    ]


def get_dashboard_data(company_id: str) -> dict:
    """The company's analytics and its newest questions."""
    return {**get_company_analytics(company_id), "recent_activities": recent_questions(company_id)}
