from app.database.db_connection import connect_to_database
from pydantic import BaseModel

# The topic of greetings, thanks and the like (app/RAG/small_talk.py). They are stored but are not
# questions: every list and figure HR and admins see leaves them out with this condition, on a
# conversation_analysis LEFT JOINed as `ca` (a question whose analysis hasn't landed yet stays in).
SMALL_TALK_TOPIC = "small_talk"
QUESTIONS_ONLY = f"ca.topic IS DISTINCT FROM '{SMALL_TALK_TOPIC}'"

class conversation_analysis(BaseModel):
    conversation_id: str
    topic:str
    department:str
    sentiment:str
    resolved:bool
    needs_hr_review:bool
    missing_document:bool

def insert_conversation_analysis(data: conversation_analysis):
    with connect_to_database() as con:
        with con.cursor() as cur:
            cur.execute(
                """
                INSERT INTO conversation_analysis (
                    conversation_id,
                    topic,
                    department,
                    sentiment,
                    resolved,
                    needs_hr_review,
                    missing_document
                )
                VALUES (%s,%s, %s, %s, %s, %s, %s)
                RETURNING *;
                """,
                (
                    data.conversation_id,
                    data.topic,
                    data.department,
                    data.sentiment,
                    data.resolved,
                    data.needs_hr_review,
                    data.missing_document
                )
            )

            response = cur.fetchone()
            con.commit()
            if response is None:
                return False
            return response


def get_conversation_analysis(conversation_id):
    with connect_to_database() as con:
        with con.cursor() as cur:
            cur.execute(
                """
                SELECT question,answer,confidence
                FROM conversations
                WHERE conversation_id=%s;
                """
            ,(conversation_id,))
            response = cur.fetchall()
            con.commit()
            if response is None:
                return False
            return response

if __name__ == '__main__':
    print(get_conversation_analysis(conversation_id="495759fd-b004-47ad-aad6-e0abd78b240d"))