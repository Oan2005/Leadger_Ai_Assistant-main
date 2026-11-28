from app.database.db_connection import connect_to_database
from app.database.crud.analysis_crud import get_company_analytics


def get_dashboard_data(company_id: str) -> dict:
    """Return full dashboard data in two database round-trips."""

    # Base analytics (already one connection inside get_company_analytics)
    base = get_company_analytics(company_id)

    with connect_to_database() as con:
        with con.cursor() as cur:

            # Recent activities
            cur.execute(
                """
                SELECT
                    c.conversation_id,
                    u.full_name,
                    ca.topic,
                    c.created_at
                FROM conversations c
                JOIN conversation_analysis ca ON c.conversation_id = ca.conversation_id
                JOIN users u ON c.user_id = u.user_id
                WHERE c.company_id = %s
                ORDER BY c.created_at DESC
                LIMIT 10;
                """,
                (company_id,),
            )
            recent_activities = [
                {
                    "conversation_id": conv_id,
                    "employee": full_name,
                    "topic": topic,
                    "created_at": created_at,
                }
                for conv_id, full_name, topic, created_at in cur.fetchall()
            ]

    return {**base, "recent_activities": recent_activities}





