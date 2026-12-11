"""Analyse conversations that have no row in conversation_analysis.

Analysis runs in the background after each answer; when it fails (provider down, out of credits,
unusable reply) the chat route logs a warning and the conversation stays unanalysed. Run this to
fill the gaps:

    python scripts/backfill_analysis.py --dry-run      # list what would be analysed
    python scripts/backfill_analysis.py                # analyse them (one LLM call each)
    python scripts/backfill_analysis.py --limit 20

Safe to re-run: it only picks conversations that still have no analysis.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from app.analysis.conversation_analysis import AnalysisFailed, analysis_process  # noqa: E402
from app.database.db_connection import connect_to_database  # noqa: E402

_MISSING_SQL = """
    SELECT c.conversation_id, c.question, c.answer, c.confidence, c.created_at
    FROM conversations c
    WHERE NOT EXISTS (SELECT 1 FROM conversation_analysis a WHERE a.conversation_id = c.conversation_id)
    ORDER BY c.created_at
    LIMIT %s
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="only list the conversations")
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args()

    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(_MISSING_SQL, (args.limit,))
        rows = cur.fetchall()
    print(f"{len(rows)} conversation(s) without analysis")

    failed = 0
    for conversation_id, question, answer, confidence, created_at in rows:
        label = f"{created_at:%Y-%m-%d} {conversation_id}  {question[:60]!r}"
        if args.dry_run:
            print(" ", label)
            continue
        try:
            fields = analysis_process(str(conversation_id), question=question, answer=answer,
                                      confidence=confidence if confidence is not None else 0.0)
            print(f"  ok      {label} -> {fields['topic']}, resolved={fields['resolved']}")
        except AnalysisFailed as e:
            failed += 1
            print(f"  FAILED  {label}: {e}")
    if not args.dry_run:
        print(f"done: {len(rows) - failed} analysed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
