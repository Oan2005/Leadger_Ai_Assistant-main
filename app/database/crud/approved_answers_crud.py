"""Approved answers (migration 011_approved_answers.sql): HR's answers the assistant reuses.

Every query filters on the company, taken from the signed-in user by the caller. An answer id from
another company is simply not found.
"""
from dataclasses import dataclass

from psycopg2 import errors
from psycopg2.extras import RealDictCursor

from app import usage_limits
from app.database.db_connection import connect_to_database
from app.plans import APPROVED_ANSWERS, get_plan
from app.RAG.approved_answers import Approved, Phrasing


@dataclass(frozen=True)
class NewQuestion:
    question: str
    normalized: str
    embedding: tuple[float, ...]


class DuplicateQuestion(Exception):
    """A question already belongs to another approved answer in the company."""

    def __init__(self, question: str):
        super().__init__(question)
        self.question = question


# -- used by chat -------------------------------------------------------------------------------

def answers_for_matching(company_id: str, language: str) -> list[Approved]:
    """The company's active approved answers in ``language``, with their phrasings and embeddings.
    Empty when the company's plan doesn't include approved answers. One query, plan included."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT co.plan, a.answer_id, a.answer, a.updated_at,
                   q.question, q.question_normalized, q.question_embedding
            FROM companies co
            LEFT JOIN approved_answers a
                   ON a.company_id = co.company_id AND a.active AND a.language = %s
            LEFT JOIN approved_answer_questions q
                   ON q.answer_id = a.answer_id AND q.company_id = co.company_id
            WHERE co.company_id = %s
            ORDER BY a.answer_id, q.position
            LIMIT 5000
        """, (language, company_id))
        rows = cur.fetchall()
    if not rows:
        return []
    if usage_limits.limits_enabled() and not get_plan(rows[0][0]).has(APPROVED_ANSWERS):
        return []
    answers: dict[str, list] = {}
    for _, answer_id, answer, updated_at, question, normalized, embedding in rows:
        if answer_id is None or question is None:
            continue
        entry = answers.setdefault(str(answer_id), [answer, updated_at, []])
        entry[2].append(Phrasing(str(answer_id), question, normalized, tuple(embedding)))
    return [Approved(answer_id, answer, tuple(phrasings), updated_at)
            for answer_id, (answer, updated_at, phrasings) in answers.items()]


def record_use(company_id: str, answer_id: str) -> None:
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE approved_answers SET use_count = use_count + 1, last_used_at = NOW()
            WHERE answer_id = %s AND company_id = %s
        """, (answer_id, company_id))


# -- managed by HR ------------------------------------------------------------------------------

_SELECT = """
    SELECT a.answer_id, a.language, a.answer, a.active, a.source_conversation_id, a.source_request_id,
           a.created_at, a.updated_at, a.use_count, a.last_used_at,
           creator.full_name AS created_by, editor.full_name AS updated_by,
           COALESCE((SELECT array_agg(q.question ORDER BY q.position)
                     FROM approved_answer_questions q
                     WHERE q.answer_id = a.answer_id AND q.company_id = a.company_id), '{}') AS questions
    FROM approved_answers a
    LEFT JOIN users creator ON creator.user_id = a.created_by
    LEFT JOIN users editor ON editor.user_id = a.updated_by
"""


def _answer(row) -> dict:
    out = dict(row)
    for key in ("answer_id", "source_conversation_id", "source_request_id"):
        out[key] = str(out[key]) if out[key] is not None else None
    out["questions"] = list(out["questions"] or [])
    return out


def list_answers(company_id: str) -> list[dict]:
    """Active answers first, then most used, then newest."""
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(_SELECT + """
            WHERE a.company_id = %s
            ORDER BY a.active DESC, a.use_count DESC, a.updated_at DESC
            LIMIT 1000
        """, (company_id,))
        return [_answer(row) for row in cur.fetchall()]


def _get(cur, company_id: str, answer_id: str) -> dict | None:
    cur.execute(_SELECT + " WHERE a.company_id = %s AND a.answer_id = %s", (company_id, answer_id))
    row = cur.fetchone()
    return _answer(row) if row else None


def get_answer(company_id: str, answer_id: str) -> dict | None:
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        return _get(cur, company_id, answer_id)


def _check_duplicates(cur, company_id: str, questions: list[NewQuestion], answer_id: str | None) -> None:
    cur.execute("""
        SELECT q.question FROM approved_answer_questions q
        WHERE q.company_id = %s AND q.question_normalized = ANY(%s)
          AND (%s::uuid IS NULL OR q.answer_id <> %s::uuid)
        LIMIT 1
    """, (company_id, [q.normalized for q in questions], answer_id, answer_id))
    row = cur.fetchone()
    if row:
        raise DuplicateQuestion(row["question"] if isinstance(row, dict) else row[0])


def _insert_questions(cur, company_id: str, answer_id: str, questions: list[NewQuestion]) -> None:
    for position, q in enumerate(questions):
        cur.execute("""
            INSERT INTO approved_answer_questions
                (answer_id, company_id, position, question, question_normalized, question_embedding)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (answer_id, company_id, position, q.question, q.normalized, list(q.embedding)))


def create_answer(company_id: str, user_id: str, language: str, answer: str, questions: list[NewQuestion],
                  source_conversation_id: str | None = None, source_request_id: str | None = None) -> dict:
    """Raises DuplicateQuestion when a question already has an approved answer."""
    with connect_to_database() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        try:
            _check_duplicates(cur, company_id, questions, None)
            cur.execute("""
                INSERT INTO approved_answers
                    (company_id, language, answer, source_conversation_id, source_request_id, created_by, updated_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING answer_id
            """, (company_id, language, answer, source_conversation_id, source_request_id, user_id, user_id))
            answer_id = str(cur.fetchone()["answer_id"])
            _insert_questions(cur, company_id, answer_id, questions)
            created = _get(cur, company_id, answer_id)
            conn.commit()
            return created
        except errors.UniqueViolation:
            conn.rollback()
            raise DuplicateQuestion(questions[0].question)
        except Exception:
            conn.rollback()
            raise


def update_answer(company_id: str, answer_id: str, user_id: str, *, language: str | None = None,
                  answer: str | None = None, questions: list[NewQuestion] | None = None,
                  active: bool | None = None) -> dict | None:
    """Changes what is given (None leaves it). Returns None when the answer isn't in the company.
    New questions replace all the old ones. Raises DuplicateQuestion like create_answer."""
    with connect_to_database() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        try:
            cur.execute("""
                UPDATE approved_answers
                SET language = COALESCE(%s, language), answer = COALESCE(%s, answer),
                    active = COALESCE(%s, active), updated_by = %s, updated_at = NOW()
                WHERE answer_id = %s AND company_id = %s
                RETURNING answer_id
            """, (language, answer, active, user_id, answer_id, company_id))
            if cur.fetchone() is None:
                conn.rollback()
                return None
            if questions is not None:
                _check_duplicates(cur, company_id, questions, answer_id)
                cur.execute("DELETE FROM approved_answer_questions WHERE answer_id = %s AND company_id = %s",
                            (answer_id, company_id))
                _insert_questions(cur, company_id, answer_id, questions)
            updated = _get(cur, company_id, answer_id)
            conn.commit()
            return updated
        except errors.UniqueViolation:
            conn.rollback()
            raise DuplicateQuestion(questions[0].question if questions else "")
        except Exception:
            conn.rollback()
            raise


def delete_answer(company_id: str, answer_id: str) -> bool:
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM approved_answers WHERE answer_id = %s AND company_id = %s", (answer_id, company_id))
        return cur.rowcount == 1


def conversation_question(company_id: str, conversation_id: str) -> str | None:
    """The question of a chat turn in the company, or None (another company's turn isn't found)."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT question FROM conversations WHERE conversation_id = %s AND company_id = %s",
                    (conversation_id, company_id))
        row = cur.fetchone()
        return row[0] if row else None


def request_in_company(company_id: str, request_id: str) -> bool:
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM hr_requests WHERE request_id = %s AND company_id = %s", (request_id, company_id))
        return cur.fetchone() is not None
