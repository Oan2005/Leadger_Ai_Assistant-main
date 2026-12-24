from app.database.db_connection import connect_to_database
from app.database.crud.analysis_crud import get_company_analytics


FLAGGED_LIMIT = 200


def get_flagged_questions(company_id: str) -> dict:
    """The questions behind the dashboard's "unresolved" and "flagged for HR review" counts, newest
    first (same conditions as get_company_analytics)."""
    with connect_to_database(autocommit=True) as con:
        with con.cursor() as cur:
            cur.execute(
                """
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
                WHERE c.company_id = %s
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


def get_dashboard_data(company_id: str) -> dict:
    """Return full dashboard data in two database round-trips."""

    # Base analytics (already one connection inside get_company_analytics)
    base = get_company_analytics(company_id)

    with connect_to_database() as con:
        with con.cursor() as cur:

            # Recent questions, with the assistant's answer, for HR and admins. LEFT JOIN: a turn
            # is listed as soon as it is stored, before its background analysis (topic) lands.
            cur.execute(
                """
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
                WHERE c.company_id = %s
                ORDER BY c.created_at DESC
                LIMIT 10;
                """,
                (company_id,),
            )
            recent_activities = [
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
                for conv_id, full_name, role, topic, created_at, question, answer, confidence in cur.fetchall()
            ]

    return {**base, "recent_activities": recent_activities}





