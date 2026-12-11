from app.database.db_connection import connect_to_database
from app.database.crud.analysis_crud import get_company_analytics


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





