from app.auth.user_auth import AuthenticatedUser, caller_profile
from app.auth.token_verifier import verifies_locally
import json
import logging
import os
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor

from app.rate_limit import limit_chat
from fastapi import Body
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .route_services import HTTPException
from .route_services import get_current_user
from .route_services import APIRouter, Depends
from ..RAG import approved_answers
from ..RAG import confidence as answer_confidence
from ..RAG import document_access
from ..RAG.citations import cited_sources
from ..RAG.follow_up import standalone_question
from ..RAG import response_cache
from ..RAG.language import ARABIC, ENGLISH, reply_language
from ..RAG.small_talk import CONFIDENCE as _SMALL_TALK_CONFIDENCE, small_talk_reply
from ..RAG.embedding.embedding_model import EMBEDDING_MODEL_NAME, encoder_model
from ..RAG.vector_database import query as retrieval
from ..RAG.vector_database.llm_response.LLM import (
    GENERATION_FINGERPRINT, LLM_response, LLM_response_stream, MalformedLLMResponse, parse_llm_answer,
)
from ..analysis.conversation_analysis import AnalysisFailed, analysis_process
from ..database.crud import approved_answers_crud
from ..database.crud.company_crud import get_namespace_by_company_id
from ..database.crud.conversation_crud import create_conversation
from ..database.crud.conversation_document_crud import create_documents_from_pinecone
from ..database.crud.users_crud import get_user_by_id
from ..usage_limits import reserve_question

logger = logging.getLogger(__name__)

# Single shared thread pool — avoids spawning a thread per request while
# keeping persistence and analysis off the hot path.
_analysis_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="analysis")

_NO_DOCS_ANSWER = (
    "I couldn't find relevant information in the available company HR documents "
    "to answer your question. Please contact the HR department directly for further assistance."
)
_NO_DOCS_CONFIDENCE = 0.0
_STREAM_ERROR = "Something went wrong while preparing an answer. Please try again."
_UNREADABLE_ANSWER = "The assistant couldn't produce a readable answer. Please try again."

# Fixed replies in the language of the question (app/RAG/language.py decides which).
_NO_DOCS_ANSWERS = {
    ENGLISH: _NO_DOCS_ANSWER,
    ARABIC: (
        "لم أجد معلومات ذات صلة في مستندات الموارد البشرية المتاحة للإجابة عن سؤالك. "
        "يرجى التواصل مع قسم الموارد البشرية مباشرةً للحصول على مزيد من المساعدة."
    ),
}
_STREAM_ERRORS = {ENGLISH: _STREAM_ERROR, ARABIC: "حدث خطأ أثناء إعداد الإجابة. يرجى المحاولة مرة أخرى."}
_UNREADABLE_ANSWERS = {ENGLISH: _UNREADABLE_ANSWER, ARABIC: "لم يتمكن المساعد من إعداد إجابة واضحة. يرجى المحاولة مرة أخرى."}
_TOP_K = 5

# Question embeddings (O5). Bounded: beyond ~4 concurrent encodes the model gains no throughput
# (measured 20.6/s with 4 threads, 23.6/s with 8) and each call only gets slower.
_EMBEDDING_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="embed")
# Reads which documents an employee may see while the question is rewritten and embedded.
_ACCESS_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="access")
_ACCESS_UNAVAILABLE = "The assistant can’t check which documents you can see right now. Please try again in a moment."
_PREFETCH_EMBEDDING = os.getenv("CHAT_PREFETCH_EMBEDDING", "true").strip().lower() != "false"
_optional_bearer = HTTPBearer(auto_error=False)

_CACHE_GENERATION_FP = response_cache.fingerprint(
    GENERATION_FINGERPRINT,
    {"top_k": _TOP_K, "min_score": retrieval._MIN_SCORE, "embedding_model": EMBEDDING_MODEL_NAME,
     "confidence": answer_confidence.VERSION},
)

employee_router = APIRouter(tags=["chat"])


class PreviousTurn(BaseModel):
    question: str = Field(max_length=4000)
    answer: str = Field("", max_length=20000)


class ChatContext(BaseModel):
    """Optional JSON body: the conversation so far, oldest first. Only used to understand
    follow-up questions (app/RAG/follow_up.py); only the last few turns are read
    (follow_up.MAX_TURNS)."""
    history: list[PreviousTurn] = Field(default_factory=list, max_length=50)


def _caller_namespace(current_user, company_id):
    """The caller's company namespace: from this request's auth context (read in the same query
    as the session, joined on the caller's own company), else looked up by company."""
    if isinstance(current_user, AuthenticatedUser):
        return current_user.namespace
    result = get_namespace_by_company_id(company_id)
    return result["namespace"] if result and result.get("success") else None


def _embedding_text(question: str) -> str:
    # Embedding the normalized text makes "Leave days?" and "leave days" retrieve identical chunks,
    # so they can share a cached answer.
    return response_cache.normalize_question(question) or question


def request_started() -> float:
    """When the request reached the endpoint's dependencies: declared first in the chat endpoints,
    so the recorded response time includes the session check, embedding, follow-up rewrite and
    retrieval, not only the LLM call."""
    return time.perf_counter()


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)


def start_question_embedding(
    question: str,
    credentials: HTTPAuthorizationCredentials | None = Depends(_optional_bearer),
) -> Future | None:
    """Starts embedding the question while get_current_user checks the session in the database;
    the two are independent. Declared before current_user, so FastAPI runs it first.

    Only for a token whose signature, issuer, audience and expiry check out locally: a request
    with a forged or expired token never costs an embedding, and a token that needs Supabase's
    remote check isn't prefetched (that check would otherwise run twice). Authorization is still
    decided by get_current_user alone; this never grants anything. Small talk is never embedded:
    it is answered before any search (_small_talk_turn)."""
    if small_talk_reply(question) is not None:
        return None
    if not _PREFETCH_EMBEDDING or credentials is None or not verifies_locally(credentials.credentials):
        return None
    return _EMBEDDING_EXECUTOR.submit(encoder_model.encode, _embedding_text(question))


def _caller_scope(current_user) -> tuple[dict, str, str]:
    """The caller's profile, company id and namespace, from this request's auth context (no query
    for a real AuthenticatedUser). 404 when the profile or the company is gone."""
    requested_info = caller_profile(current_user, get_user_by_id)
    if not requested_info:
        raise HTTPException(status_code=404, detail="User not found")
    company_id = requested_info["company_id"]
    namespace = _caller_namespace(current_user, company_id)
    if not namespace:
        raise HTTPException(status_code=404, detail="Company not found")
    return requested_info, company_id, str(namespace).lower()


def _retrieve(question: str, current_user, question_vector: Future | None = None, history=None):
    """Resolve the company from the signed-in user (never from the request) and retrieve context.

    Returns (company_id, user_id, docs, cache_request, search_question, approved): ``search_question``
    is the question made standalone using ``history`` (the question itself when it needs no history),
    and is what gets retrieved, answered and cached. ``approved`` is HR's approved answer for it
    (app/RAG/approved_answers.py), if there is one: then nothing is retrieved (docs is empty)."""
    requested_info, company_id, namespace = _caller_scope(current_user)
    # Employees only search the documents they may see (department documents); admins and HR see all.
    role = requested_info.get("role")
    access_future = None
    if not document_access.sees_everything(role):
        access_future = _ACCESS_EXECUTOR.submit(
            document_access.for_person, company_id, requested_info["user_id"], role,
        )
    search_question = question
    if history:
        search_question = standalone_question(question, history)
    if search_question != question:
        logger.info("Follow-up question rewritten for retrieval")
        if question_vector is not None:
            question_vector.cancel()  # embeds the question as typed, which is no longer searched
        vector = encoder_model.encode(_embedding_text(search_question))
    elif question_vector is not None:
        vector = question_vector.result()
    else:
        vector = encoder_model.encode(_embedding_text(question))
    # In the language the employee wrote in, like the reply.
    approved = approved_answers.find(company_id, search_question, vector, reply_language(question))
    if approved:
        if access_future is not None:
            access_future.cancel()
        return company_id, requested_info["user_id"], [], None, search_question, approved
    access = None
    if access_future is not None:
        try:
            access = access_future.result()
        except document_access.AccessUnavailable:
            # Never fall back to searching everything.
            logger.exception("Document access unavailable for a member of company %s", company_id)
            raise HTTPException(status_code=503, detail=_ACCESS_UNAVAILABLE)
    docs = retrieval.pinecone_query(
        employee_question=search_question,
        top_k=_TOP_K,
        employee_namespace=namespace,
        query_vector=vector,
        access=access,
    )
    # Every role in a company searches the same namespace. Department restrictions need no extra
    # scope: an entry is only reused for the exact chunks it was built from (context_fp), and an
    # employee's search only returns chunks they may see (app/RAG/document_access.py).
    cache_request = response_cache.prepare(
        company_id=company_id,
        # Separate cache entries per reply language: bge-m3 rates a question and its translation as
        # near-duplicates, so a shared entry would answer an Arabic question in English.
        access_scope=f"namespace:{namespace}|lang:{reply_language(question)}",
        question=search_question,
        embedding=vector,
        docs=docs,
        generation_fp=_CACHE_GENERATION_FP,
    )
    return company_id, requested_info["user_id"], docs, cache_request, search_question, None


def _persist_and_analyse(
    company_id: str,
    session_id: str,
    user_id: str,
    question: str,
    answer: str,
    confidence: float,
    response_time_ms: float,
    usage,
    docs: list[dict],
    cached: bool = False,
    conversation_id: str | None = None,
    approved_answer_id: str | None = None,
) -> None:
    try:
        insert_request = create_conversation(
            conversation_id=conversation_id,
            company_id=company_id,
            session_id=session_id,
            user_id=user_id,
            question=question,
            answer=answer,
            response_time_ms=response_time_ms,
            confidence=confidence,
            prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            completion_tokens=getattr(usage, "completion_tokens", 0) or 0,
            cached=cached,
            approved_answer_id=approved_answer_id,
        )
    except Exception:
        logger.exception("Failed to persist conversation for session %s", session_id)
        return
    if not insert_request or not insert_request.get("success"):
        logger.error("Failed to persist conversation for session %s", session_id)
        return

    conversation_id = insert_request["conversation_id"]
    if docs:
        try:
            create_documents_from_pinecone(conversation_id=conversation_id, pinecone_documents=docs)
        except Exception:
            logger.exception("Failed to save conversation documents for %s", conversation_id)
    try:
        analysis_process(conversation_id, question=question, answer=answer, confidence=confidence)
    except AnalysisFailed as e:
        # Expected failures (provider down, out of credits, unusable reply): one line, no traceback.
        # scripts/backfill_analysis.py analyses these conversations later.
        logger.warning("Analysis failed for conversation %s: %s", conversation_id, e)
    except Exception:
        logger.exception("Analysis failed for conversation %s", conversation_id)


def _serve_from_cache(cache_request, company_id, session_id, user_id, question, docs, started,
                      conversation_id=None):
    hit = response_cache.lookup(cache_request) if cache_request else None
    if hit is None:
        return None
    response_time_ms = _elapsed_ms(started)
    _analysis_pool.submit(response_cache.record_hit, hit)
    _analysis_pool.submit(
        _persist_and_analyse, company_id, session_id, user_id, question,
        hit.answer, hit.confidence, response_time_ms, None, docs, True, conversation_id=conversation_id,
    )
    return hit


def _record_approved_use(company_id: str, answer_id: str) -> None:
    try:
        approved_answers_crud.record_use(company_id, answer_id)
    except Exception:
        logger.exception("Failed to count a use of approved answer %s", answer_id)


def _serve_approved(approved, company_id, session_id, user_id, question, started, conversation_id) -> dict:
    """Records an approved answer being given, and returns the fields the client gets with it."""
    _analysis_pool.submit(_record_approved_use, company_id, approved.answer_id)
    _analysis_pool.submit(
        _persist_and_analyse, company_id, session_id, user_id, question,
        approved.answer, approved_answers.CONFIDENCE, _elapsed_ms(started), None, [],
        conversation_id=conversation_id, approved_answer_id=approved.answer_id,
    )
    updated_at = approved.updated_at.isoformat().replace("+00:00", "Z") if approved.updated_at else None
    return {"answer": approved.answer, "confidence": approved_answers.CONFIDENCE, "sources": [],
            "session_id": session_id, "conversation_id": conversation_id, "cached": False,
            "approved": {"answer_id": approved.answer_id, "updated_at": updated_at}}


def _small_talk_turn(question: str, current_user, session_id: str, conversation_id: str, started: float) -> dict | None:
    """Greetings, thanks, goodbyes, "who are you?" and "can I ask a question?": answered before anything is
    embedded, searched or looked up, so the reply is immediate. They never reach the LLM and don't
    count against the daily question limit. The whole message must be small talk
    (app/RAG/small_talk.py), so "hi, how many leave days do I get?" is still a question. None for
    anything else."""
    reply = small_talk_reply(question)
    if reply is None:
        return None
    requested_info, company_id, _ = _caller_scope(current_user)
    _analysis_pool.submit(
        _persist_and_analyse, company_id, session_id, requested_info["user_id"], question,
        reply, _SMALL_TALK_CONFIDENCE, _elapsed_ms(started), None, [], conversation_id=conversation_id,
    )
    return {"answer": reply, "confidence": _SMALL_TALK_CONFIDENCE, "sources": [], "session_id": session_id,
            "conversation_id": conversation_id, "cached": False}


def _no_documents_reply(question: str, docs: list[dict]) -> tuple[str, float] | None:
    """The standard "contact HR" message when no chunk passed the relevance threshold, without
    asking the LLM. None means ask the LLM."""
    if not docs:
        return _NO_DOCS_ANSWERS[reply_language(question)], _NO_DOCS_CONFIDENCE
    return None


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def _event_stream(events) -> StreamingResponse:
    return StreamingResponse(events, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@employee_router.post("/employee/question")
def employee_chat(
    question: str,
    session_id: str | None = None,
    started: float = Depends(request_started),  # first, so the clock starts before anything else
    question_vector: Future | None = Depends(start_question_embedding),  # must precede current_user
    current_user=Depends(get_current_user),
    _rate_limit: None = Depends(limit_chat),
    context: ChatContext | None = Body(None),
):
    session_id = session_id or str(uuid.uuid4())
    # This turn's id, returned to the client so it can send the turn to HR (hr_requests_route.py).
    conversation_id = str(uuid.uuid4())
    small_talk = _small_talk_turn(question, current_user, session_id, conversation_id, started)
    if small_talk:
        return small_talk
    company_id, user_id, docs, cache_request, search_question, approved = _retrieve(
        question, current_user, question_vector, context.history if context else None,
    )
    language = reply_language(question)  # the employee's language, also for a rewritten follow-up

    if approved:
        reserve_question(company_id)  # counts like any answer (429 when the day's are used up)
        return _serve_approved(approved, company_id, session_id, user_id, question, started, conversation_id)

    canned = _no_documents_reply(question, docs)
    if canned:
        answer, confidence = canned
        _analysis_pool.submit(
            _persist_and_analyse, company_id, session_id, user_id, question,
            answer, confidence, _elapsed_ms(started), None, [], conversation_id=conversation_id,
        )
        return {"answer": answer, "confidence": confidence, "sources": [], "session_id": session_id,
                "conversation_id": conversation_id, "cached": False}

    # Counts against the company's daily limit (429 when used up); given back if the answer fails.
    reservation = reserve_question(company_id)
    try:
        hit = _serve_from_cache(cache_request, company_id, session_id, user_id, question, docs, started,
                               conversation_id)
        if hit:
            return {"answer": hit.answer, "confidence": hit.confidence, "sources": hit.sources,
                    "session_id": session_id, "conversation_id": conversation_id, "cached": True}

        chat_response = LLM_response(employee_question=search_question, docs=docs, language=language)
        response_time_ms = _elapsed_ms(started)

        try:
            llm_response = parse_llm_answer(chat_response["response"], doc_count=len(docs))
        except MalformedLLMResponse as e:
            logger.warning("Unusable LLM reply for session %s (%s, model %s)", session_id, e, chat_response.get("model"))
            raise HTTPException(status_code=502, detail=_UNREADABLE_ANSWERS[language])
    except Exception:
        reservation.release()
        raise
    answer = llm_response["answer"]
    confidence = answer_confidence.blended_confidence(llm_response["confidence"], docs)
    sources = cited_sources(llm_response["sources"], docs, answer)

    _analysis_pool.submit(
        _persist_and_analyse, company_id, session_id, user_id, question,
        answer, confidence, response_time_ms, chat_response["usage"], docs, conversation_id=conversation_id,
    )
    if cache_request:
        _analysis_pool.submit(
            response_cache.store, cache_request, answer, confidence,
            chat_response["usage"], chat_response["model"], sources,
        )
    return {"answer": answer, "confidence": confidence, "sources": sources, "session_id": session_id,
            "conversation_id": conversation_id, "cached": False}


@employee_router.post("/employee/question/stream")
def employee_chat_stream(
    question: str,
    session_id: str | None = None,
    started: float = Depends(request_started),  # first, so the clock starts before anything else
    question_vector: Future | None = Depends(start_question_embedding),  # must precede current_user
    current_user=Depends(get_current_user),
    _rate_limit: None = Depends(limit_chat),
    context: ChatContext | None = Body(None),
):
    """Server-Sent Events: `delta` events carry answer text as it is generated,
    then a final `done` event (answer, confidence, sources, session_id, conversation_id, cached, and
    ``approved`` when HR's approved answer was given) or an `error` event.
    The optional JSON body (ChatContext) carries the conversation so far, for follow-up questions.
    ``sources`` lists the files the answer cites: ``[{"document_id", "filename", "sections"}]``."""
    session_id = session_id or str(uuid.uuid4())
    # This turn's id, returned to the client so it can send the turn to HR (hr_requests_route.py).
    conversation_id = str(uuid.uuid4())
    small_talk = _small_talk_turn(question, current_user, session_id, conversation_id, started)
    if small_talk:
        def small_talk_events():
            yield _sse({"type": "delta", "text": small_talk["answer"]})
            yield _sse({"type": "done", **small_talk})
        return _event_stream(small_talk_events())
    company_id, user_id, docs, cache_request, search_question, approved = _retrieve(
        question, current_user, question_vector, context.history if context else None,
    )
    language = reply_language(question)  # the employee's language, also for a rewritten follow-up
    canned = None if approved else _no_documents_reply(question, docs)
    # Counted before the response starts, so a used-up daily limit is a plain 429 rather than an
    # event inside a 200 stream. Given back if the answer fails.
    reservation = None if canned else reserve_question(company_id)

    def events():
        if approved:
            done = _serve_approved(approved, company_id, session_id, user_id, question, started, conversation_id)
            yield _sse({"type": "delta", "text": done["answer"]})
            yield _sse({"type": "done", **done})
            return
        if canned:
            answer, confidence = canned
            _analysis_pool.submit(
                _persist_and_analyse, company_id, session_id, user_id, question,
                answer, confidence, _elapsed_ms(started), None, [], conversation_id=conversation_id,
            )
            yield _sse({"type": "delta", "text": answer})
            yield _sse({"type": "done", "answer": answer, "confidence": confidence, "sources": [],
                        "session_id": session_id, "conversation_id": conversation_id, "cached": False})
            return

        hit = _serve_from_cache(cache_request, company_id, session_id, user_id, question, docs, started,
                               conversation_id)
        if hit:
            yield _sse({"type": "delta", "text": hit.answer})
            yield _sse({"type": "done", "answer": hit.answer, "confidence": hit.confidence,
                        "sources": hit.sources, "session_id": session_id, "conversation_id": conversation_id,
                        "cached": True})
            return

        result = None
        try:
            for kind, payload in LLM_response_stream(employee_question=search_question, docs=docs, language=language):
                if kind == "delta":
                    yield _sse({"type": "delta", "text": payload})
                else:
                    result = payload
        except Exception:
            logger.exception("Streaming answer failed for session %s", session_id)
            reservation.release()
            yield _sse({"type": "error", "detail": _STREAM_ERRORS[language]})
            return
        # Until the whole answer has streamed: what the employee waited for a complete answer.
        response_time_ms = _elapsed_ms(started)
        confidence = answer_confidence.blended_confidence(result["confidence"], docs)
        sources = cited_sources(result.get("sources"), docs, result["answer"])

        _analysis_pool.submit(
            _persist_and_analyse, company_id, session_id, user_id, question,
            result["answer"], confidence, response_time_ms, result["usage"], docs,
            conversation_id=conversation_id,
        )
        if cache_request:
            _analysis_pool.submit(
                response_cache.store, cache_request, result["answer"], confidence,
                result["usage"], result["model"], sources,
            )
        yield _sse({"type": "done", "answer": result["answer"], "confidence": confidence, "sources": sources,
                    "session_id": session_id, "conversation_id": conversation_id, "cached": False})

    return _event_stream(events())
