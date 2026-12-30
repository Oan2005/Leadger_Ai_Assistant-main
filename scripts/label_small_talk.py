"""Label greetings, thanks and the like that were stored before they had their own topic.

HR and admins no longer see small talk in lists or figures; it is recognised by its topic
(conversation_analysis_crud.SMALL_TALK_TOPIC), which new messages get by themselves. Older ones need
this once, after deploying (and again if app/RAG/small_talk.py learns new phrases):

    python scripts/label_small_talk.py              # list what would be labelled, change nothing
    python scripts/label_small_talk.py --apply      # label them

Only the analysis labels change: no conversation is edited or deleted. Safe to re-run.
Conversations with no analysis at all are left to scripts/backfill_analysis.py.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from app.analysis.conversation_analysis import classify  # noqa: E402
from app.database.crud.conversation_analysis_crud import SMALL_TALK_TOPIC  # noqa: E402
from app.database.db_connection import connect_to_database  # noqa: E402
from app.RAG.small_talk import small_talk_kind  # noqa: E402

# Small talk is always a short message (small_talk.py), so longer questions aren't read.
_CANDIDATES_SQL = """
    SELECT c.conversation_id::text, c.question, a.topic
    FROM conversations c JOIN conversation_analysis a ON a.conversation_id = c.conversation_id
    WHERE a.topic IS DISTINCT FROM %s AND length(c.question) <= 200
    ORDER BY c.created_at
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="save the labels (without it, only list them)")
    args = parser.parse_args(argv)

    with connect_to_database() as conn, conn.cursor() as cur:
        cur.execute(_CANDIDATES_SQL, (SMALL_TALK_TOPIC,))
        rows = [row for row in cur.fetchall() if small_talk_kind(row[1])]
        for conversation_id, question, topic in rows:
            print(f"  {conversation_id}  {topic} -> {SMALL_TALK_TOPIC}  {question!r}")
            if args.apply:
                fields = classify(question, "", 1.0)  # small talk is labelled without the LLM
                cur.execute(
                    """UPDATE conversation_analysis
                       SET topic = %(topic)s, department = %(department)s, sentiment = %(sentiment)s, resolved = %(resolved)s,
                           needs_hr_review = %(needs_hr_review)s, missing_document = %(missing_document)s
                       WHERE conversation_id = %(conversation_id)s""",
                    {**fields, "conversation_id": conversation_id},
                )
        conn.commit()
    print(f"{len(rows)} message(s) {'labelled' if args.apply else 'to label; run again with --apply to save'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
