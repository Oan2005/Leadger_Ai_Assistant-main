"""Approved answers (Pro and Max): HR and admins write or correct an answer once, and the
assistant gives it whenever an employee asks that question again (app/RAG/approved_answers.py).

The company always comes from the signed-in user's record. An answer is in one language (the
language it is written in), and its questions must be too: only questions asked in that language
can get it.
"""
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import audit
from app.auth.user_auth import caller_profile, require_hr_admin
from app.database.crud import approved_answers_crud as crud
from app.database.crud.users_crud import get_user_by_id
from app.plans import APPROVED_ANSWERS
from app.rate_limit import limit_answer_check
from app.RAG import approved_answers as matching
from app.RAG import response_cache
from app.RAG.embedding.embedding_model import encoder_model
from app.RAG.language import reply_language
from app.usage_limits import ensure_feature

logger = logging.getLogger(__name__)
approved_answers_route = APIRouter(tags=["approved answers"])

_UNAVAILABLE = "Approved answers are unavailable right now. Please try again."
_NOT_FOUND = "Approved answer not found."
# Questions the matcher would never use (response_cache.bypass_reason), with what to do instead.
_UNMATCHABLE = {
    "long question": "Keep each question under 500 characters.",
    "contains personal data": "Remove personal details (email addresses, phone or ID numbers) from the questions.",
    "time-sensitive": "Questions about “today”, “latest” or other changing information can’t have an approved answer.",
}


class AnswerIn(BaseModel):
    questions: list[str] = Field(min_length=1, max_length=matching.MAX_QUESTIONS)
    answer: str = Field(max_length=matching.MAX_ANSWER_CHARS)
    # Where it came from: the chat turn it corrects, or the HR request whose reply it reuses.
    source_conversation_id: UUID | None = None
    source_request_id: UUID | None = None


class AnswerUpdate(BaseModel):
    questions: list[str] | None = Field(None, min_length=1, max_length=matching.MAX_QUESTIONS)
    answer: str | None = Field(None, max_length=matching.MAX_ANSWER_CHARS)
    active: bool | None = None


class TryQuestion(BaseModel):
    question: str = Field(max_length=4000)


def _caller(current_user) -> tuple[str, str]:
    profile = caller_profile(current_user, get_user_by_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="User not found.")
    company_id = str(profile["company_id"])
    ensure_feature(company_id, APPROVED_ANSWERS)
    return company_id, str(profile["user_id"])


def _record(current_user, action: str, answer: dict, details: dict | None = None) -> None:
    """An audit entry naming the answer by its first question."""
    questions = answer.get("questions") or []
    first = questions[0] if questions else None
    label = (first.get("question") if isinstance(first, dict) else first) if first else None
    audit.record(audit.lookup(caller_profile, current_user, get_user_by_id), action, target_type="approved_answer",
                 target_id=answer.get("answer_id"), target_label=label, details=details)


def _embed(question: str) -> tuple[float, ...]:
    # The same text chat embeds (employee_assistant_route._embedding_text), so similarities compare.
    return matching.unit(encoder_model.encode(matching.normalize(question) or question))


def _clean_answer(answer: str) -> tuple[str, str]:
    answer = answer.strip()
    if not answer:
        raise HTTPException(status_code=422, detail="Write the answer.")
    return answer, reply_language(answer)


def _clean_questions(questions: list[str], language: str) -> list[crud.NewQuestion]:
    """Trimmed, without blanks or repeats, each checked to be usable, then embedded."""
    cleaned, seen = [], set()
    for question in questions:
        question = " ".join(question.split())
        normalized = matching.normalize(question)
        if not normalized or normalized in seen:
            continue
        reason = response_cache.bypass_reason(question)
        if reason:
            raise HTTPException(status_code=422, detail=_UNMATCHABLE.get(reason, "This question can’t have an approved answer."))
        if reply_language(question) != language:
            raise HTTPException(status_code=422, detail="Write the questions in the same language as the answer.")
        seen.add(normalized)
        cleaned.append((question, normalized))
    if not cleaned:
        raise HTTPException(status_code=422, detail="Add at least one question.")
    return [crud.NewQuestion(q, n, _embed(q)) for q, n in cleaned]


def _duplicate(e: crud.DuplicateQuestion) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={"code": "duplicate_question", "question": e.question,
                "message": "Another approved answer already covers this question. Edit that one instead."},
    )


@approved_answers_route.get("/approved-answers")
def list_approved_answers(current_user=Depends(require_hr_admin)):
    company_id, _ = _caller(current_user)
    try:
        return {"answers": crud.list_answers(company_id)}
    except Exception:
        logger.exception("Failed to list approved answers for company %s", company_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)


@approved_answers_route.post("/approved-answers", status_code=201)
def create_approved_answer(body: AnswerIn, current_user=Depends(require_hr_admin)):
    company_id, user_id = _caller(current_user)
    answer, language = _clean_answer(body.answer)
    questions = _clean_questions(body.questions, language)
    conversation_id = str(body.source_conversation_id) if body.source_conversation_id else None
    request_id = str(body.source_request_id) if body.source_request_id else None
    try:
        if conversation_id and crud.conversation_question(company_id, conversation_id) is None:
            raise HTTPException(status_code=404, detail="Question not found.")
        if request_id and not crud.request_in_company(company_id, request_id):
            raise HTTPException(status_code=404, detail="Request not found.")
        created = crud.create_answer(company_id, user_id, language, answer, questions, conversation_id, request_id)
    except crud.DuplicateQuestion as e:
        raise _duplicate(e)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to save an approved answer for company %s", company_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    logger.info("Approved answer %s created in company %s by %s", created["answer_id"], company_id, user_id)
    _record(current_user, "approved_answer.created", created)
    return {"answer": created}


@approved_answers_route.put("/approved-answers/{answer_id}")
def update_approved_answer(answer_id: UUID, body: AnswerUpdate, current_user=Depends(require_hr_admin)):
    company_id, user_id = _caller(current_user)
    try:
        current = crud.get_answer(company_id, str(answer_id))
    except Exception:
        logger.exception("Failed to read approved answer %s", answer_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    if current is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)

    answer, language = (None, current["language"])
    if body.answer is not None:
        answer, language = _clean_answer(body.answer)
    questions = None
    if body.questions is not None:
        questions = _clean_questions(body.questions, language)
    elif language != current["language"]:
        # A new answer in another language would leave the old questions unmatchable.
        raise HTTPException(status_code=422, detail="Write the questions in the same language as the answer.")
    try:
        updated = crud.update_answer(company_id, str(answer_id), user_id, language=language if answer else None,
                                     answer=answer, questions=questions, active=body.active)
    except crud.DuplicateQuestion as e:
        raise _duplicate(e)
    except Exception:
        logger.exception("Failed to update approved answer %s", answer_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    if updated is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    logger.info("Approved answer %s updated by %s", answer_id, user_id)
    changed = [field for field, value in (("answer", body.answer), ("questions", body.questions)) if value is not None]
    if body.active is not None and body.active != current.get("active"):
        changed.append("active")
    if changed:
        _record(current_user, "approved_answer.updated", updated, {"changed": changed, "active": updated.get("active")})
    return {"answer": updated}


@approved_answers_route.delete("/approved-answers/{answer_id}")
def delete_approved_answer(answer_id: UUID, current_user=Depends(require_hr_admin)):
    company_id, user_id = _caller(current_user)
    try:
        existing = audit.lookup(crud.get_answer, company_id, str(answer_id))
        deleted = crud.delete_answer(company_id, str(answer_id))
    except Exception:
        logger.exception("Failed to delete approved answer %s", answer_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    if not deleted:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    logger.info("Approved answer %s deleted by %s", answer_id, user_id)
    _record(current_user, "approved_answer.deleted", existing or {"answer_id": str(answer_id)})
    return {"deleted": True}


@approved_answers_route.post("/approved-answers/try", dependencies=[Depends(limit_answer_check)])
def try_question(body: TryQuestion, current_user=Depends(require_hr_admin)):
    """Which approved answer an employee asking ``question`` would get, exactly as chat decides,
    without asking the assistant or recording anything. Follow-ups aren't rewritten here."""
    company_id, _ = _caller(current_user)
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=422, detail="Type a question to try.")
    hit = matching.find(company_id, question, _embed(question), reply_language(question))
    if hit is None:
        return {"match": None}
    try:
        answer = crud.get_answer(company_id, hit.answer_id)
    except Exception:
        answer = None
    return {
        "match": {"answer_id": hit.answer_id, "kind": hit.kind, "similarity": round(hit.similarity, 3),
                  "questions": (answer or {}).get("questions", []), "answer": hit.answer},
    }
