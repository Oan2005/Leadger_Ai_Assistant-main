"""
response_cache
==============

Company-scoped cache of final chat answers.

An entry is only reusable when everything that was sent to the LLM is the same:
the company, its retrieval scope, the prompt/model/sampling/retrieval settings
(``generation_fp``) and the exact retrieved chunks including their text
(``context_fp``). Because the lookup runs after retrieval, adding, editing,
archiving or deleting a document changes what is retrieved and therefore the key;
the lookup also re-checks in the database that every supporting document is
still ``ready`` for this company.

Two kinds of hit:
- exact: same normalized question.
- semantic: a reworded question that retrieved the identical chunks, is very close
  in embedding space, and passes the intent checks in ``_semantic_match``.

Storage is the ``llm_response_cache`` table (app/database/migrations/001_llm_response_cache.sql).
Any cache failure is logged and treated as a miss, so chat never depends on it.
"""
import hashlib
import json
import logging
import os
import re
import unicodedata
from dataclasses import dataclass, field

import numpy as np
from dotenv import load_dotenv

from app.database.db_connection import connect_to_database

load_dotenv()

logger = logging.getLogger(__name__)

ENABLED = os.getenv("LLM_CACHE_ENABLED", "true").strip().lower() != "false"
SEMANTIC_ENABLED = os.getenv("LLM_CACHE_SEMANTIC", "true").strip().lower() != "false"
TTL_HOURS = float(os.getenv("LLM_CACHE_TTL_HOURS", "168"))

# Measured on bge-base-en-v1.5: questions with different answers ("part-time" vs
# "full-time", "with" vs "without approval", "3" vs "5 times") score 0.92-0.93, so
# similarity is never enough on its own.
SEMANTIC_THRESHOLD = 0.93
MIN_CONFIDENCE_TO_STORE = 0.7
MIN_CONFIDENCE_FOR_SEMANTIC = 0.85
_MAX_QUESTION_CHARS = 500

_TIME_SENSITIVE = re.compile(
    r"\b(today|tonight|tomorrow|yesterday|right now|at the moment|latest|news|weather|"
    r"stock|exchange rate|what time|what day|what date|current (?:date|time|day))\b"
)
_PERSONAL_DATA = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|\+?\d[\d\s().-]{7,}\d|\b\d{6,}\b")
_NOT_FOUND = ("couldn't find", "could not find", "couldn’t find")

_WORD = re.compile(r"[^\W_]+(?:['’-][^\W_]+)*")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_NUMBER_WORDS = frozenset(
    "one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty "
    "forty fifty sixty hundred thousand first third fourth fifth half double twice".split()
)
_NEGATIONS = frozenset("not no never without cannot except unless nor neither none".split())
# Words that pick out a different group, leave type or situation, and so a different answer.
_QUALIFIERS = frozenset("""
    part-time full-time temporary seasonal permanent contract contractor consultant freelancer
    intern internship trainee apprentice probation probationary manager supervisor director
    executive senior junior new existing former remote onsite hybrid overtime weekend holiday
    night shift annual sick maternity paternity parental emergency bereavement compassionate
    unpaid paid study exam hajj umrah marriage wedding medical dental vision optical life
    spouse wife husband child children dependent family parent resignation resign termination
    terminate dismissal retirement promotion transfer relocation bonus salary housing transport
    travel international domestic local male female saudi expat foreign national
""".split())
_STOPWORDS = frozenset("""
    a about above after again all also am an and any are as at be because been before being
    below between both but by can could did do does doing done during each either else ever
    every few for from get gets getting got had has have having he her here hers him his how
    i if in into is it its just let like many may me might more most much must my myself need
    of off on once only or other our ours out over own per please same shall she should so
    some such than that the their them then there these they this those through to too under
    until up us very was we were what when where whether which while who whom why will with
    would yes yet you your yours tell know explain give want work works allowed able
""".split())


@dataclass(frozen=True)
class CacheRequest:
    company_id: str
    cache_key: str
    generation_fp: str
    context_fp: str
    question: str
    embedding: tuple[float, ...]
    document_ids: tuple[str, ...]
    context_words: frozenset[str]


@dataclass(frozen=True)
class CacheHit:
    entry_id: str
    company_id: str
    answer: str
    confidence: float
    kind: str
    similarity: float
    tokens_saved: int
    sources: list = field(default_factory=list)


def _sha256(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def fingerprint(*parts) -> str:
    return _sha256(list(parts))


def normalize_question(question: str) -> str:
    text = unicodedata.normalize("NFKC", question).casefold()
    text = re.sub(r"\s+", " ", text).strip()
    return text.rstrip("?!.؟ ").strip()


def _words(text: str) -> list[str]:
    text = re.sub(r"\b(part|full)[\s-]+time\b", r"\1-time", text.casefold())
    words = []
    for word in _WORD.findall(text):
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        words.append(word)
    return words


def _content_words(text: str) -> set[str]:
    return {w for w in _words(text) if len(w) >= 3 and w not in _STOPWORDS}


def _intent_signature(question: str) -> tuple:
    words = _words(question)
    numbers = set(_NUMBER.findall(question)) | {w for w in words if w in _NUMBER_WORDS}
    negated = any(w in _NEGATIONS or w.endswith(("n't", "n’t")) for w in words)
    return frozenset(numbers), negated, frozenset(w for w in words if w in _QUALIFIERS)


def bypass_reason(question: str) -> str | None:
    """Why this question must not be served from or written to the cache, if it must not."""
    if len(question) > _MAX_QUESTION_CHARS:
        return "long question"
    text = question.casefold()
    if _PERSONAL_DATA.search(text):
        return "contains personal data"
    if _TIME_SENSITIVE.search(text):
        return "time-sensitive"
    return None


def prepare(
    company_id: str,
    access_scope: str,
    question: str,
    embedding,
    docs: list[dict],
    generation_fp: str,
) -> CacheRequest | None:
    """Build the lookup for one request, or None when this request must bypass the cache.

    ``company_id`` must come from the authenticated user's record, never from the client."""
    if not ENABLED or not company_id or not docs:
        return None
    reason = bypass_reason(question)
    if reason:
        logger.info("LLM cache bypassed: %s", reason)
        return None
    normalized = normalize_question(question)
    if not normalized:
        return None

    company_id = str(company_id)
    context_fp = _sha256(sorted(
        [str(d["document_id"]), int(d["chunk_index"]), hashlib.sha256(d["text"].encode()).hexdigest()]
        for d in docs
    ))
    scope_fp = fingerprint(generation_fp, access_scope)
    vector = np.asarray(embedding, dtype=np.float32)
    vector = vector / (np.linalg.norm(vector) or 1.0)
    return CacheRequest(
        company_id=company_id,
        cache_key=fingerprint(company_id, scope_fp, context_fp, normalized),
        generation_fp=scope_fp,
        context_fp=context_fp,
        question=normalized,
        embedding=tuple(float(x) for x in vector),
        document_ids=tuple(sorted({str(d["document_id"]) for d in docs})),
        context_words=frozenset(_words(" ".join(d["text"] for d in docs))),
    )


def _semantic_match(request: CacheRequest, cached_question: str, cached_answer: str,
                    confidence: float, similarity: float) -> bool:
    if similarity < SEMANTIC_THRESHOLD or confidence < MIN_CONFIDENCE_FOR_SEMANTIC:
        return False
    if _intent_signature(cached_question) != _intent_signature(request.question):
        return False
    # Never hand one employee an answer that repeats details only the original asker gave.
    asker_only = _content_words(cached_question) - _content_words(request.question) - request.context_words
    return not (asker_only & set(_words(cached_answer)))


_LOOKUP_SQL = """
    SELECT c.id, c.company_id, c.cache_key, c.question_normalized, c.question_embedding,
           c.answer, c.confidence, c.prompt_tokens + c.completion_tokens, c.sources
    FROM llm_response_cache c
    WHERE c.company_id = %(company_id)s
      AND c.generation_fp = %(generation_fp)s
      AND c.context_fp = %(context_fp)s
      AND c.expires_at > NOW()
      AND (c.cache_key = %(cache_key)s OR %(semantic)s)
      AND (
          SELECT COUNT(*) FROM documents d
          WHERE d.company_id = %(company_id)s
            AND d.status = 'ready'
            AND d.document_id = ANY(%(document_ids)s::uuid[])
      ) = %(document_count)s
    LIMIT 50
"""


def lookup(request: CacheRequest) -> CacheHit | None:
    try:
        with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
            cur.execute(_LOOKUP_SQL, {
                "company_id": request.company_id,
                "generation_fp": request.generation_fp,
                "context_fp": request.context_fp,
                "cache_key": request.cache_key,
                "semantic": SEMANTIC_ENABLED,
                "document_ids": list(request.document_ids),
                "document_count": len(request.document_ids),
            })
            rows = cur.fetchall()
    except Exception:
        logger.exception("LLM cache lookup failed; answering without the cache")
        return None

    query = np.asarray(request.embedding, dtype=np.float32)
    candidates = []
    for entry_id, company_id, key, question, embedding, answer, confidence, tokens, sources in rows:
        # The SQL already filters by company; checked again so no query change can leak entries.
        if str(company_id) != request.company_id:
            continue
        if key == request.cache_key:
            return _hit(entry_id, company_id, answer, confidence, "exact", 1.0, tokens, sources)
        similarity = float(query @ np.asarray(embedding, dtype=np.float32))
        candidates.append((similarity, entry_id, company_id, question, answer, confidence, tokens, sources))

    for similarity, entry_id, company_id, question, answer, confidence, tokens, sources in sorted(
        candidates, key=lambda c: c[0], reverse=True,
    ):
        if _semantic_match(request, question, answer, confidence, similarity):
            return _hit(entry_id, company_id, answer, confidence, "semantic", similarity, tokens, sources)
    return None


def _hit(entry_id, company_id, answer, confidence, kind, similarity, tokens, sources) -> CacheHit:
    logger.info("LLM cache %s hit for company %s (similarity %.3f, ~%d tokens saved)",
                kind, company_id, similarity, tokens)
    # The entry was generated from these exact chunks (context_fp matches), so its sources still apply.
    return CacheHit(str(entry_id), str(company_id), answer, float(confidence), kind, similarity, int(tokens),
                    sources if isinstance(sources, list) else [])


def says_not_found(answer) -> bool:
    return isinstance(answer, str) and any(marker in answer.casefold() for marker in _NOT_FOUND)


def unstorable_reason(answer, confidence) -> str | None:
    if not isinstance(answer, str) or not answer.strip():
        return "empty answer"
    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        return "confidence is not a number"
    if confidence < MIN_CONFIDENCE_TO_STORE:
        return "low confidence"
    if says_not_found(answer):
        return "answer says the information was not found"
    return None


_STORE_SQL = """
    INSERT INTO llm_response_cache (
        company_id, cache_key, generation_fp, context_fp, question_normalized, question_embedding,
        answer, confidence, document_ids, model, prompt_tokens, completion_tokens, expires_at, sources
    )
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::uuid[], %s, %s, %s, NOW() + %s * INTERVAL '1 hour', %s::jsonb)
    ON CONFLICT (company_id, cache_key) DO NOTHING
"""


def store(request: CacheRequest, answer, confidence, usage=None, model: str | None = None,
          sources: list | None = None) -> bool:
    """Save a freshly generated answer. Only complete, well-supported answers are kept."""
    reason = unstorable_reason(answer, confidence)
    if reason:
        logger.info("LLM answer not cached: %s", reason)
        return False
    try:
        with connect_to_database() as conn, conn.cursor() as cur:
            cur.execute(
                "DELETE FROM llm_response_cache WHERE company_id = %s AND expires_at <= NOW()",
                (request.company_id,),
            )
            cur.execute(_STORE_SQL, (
                request.company_id, request.cache_key, request.generation_fp, request.context_fp,
                request.question, list(request.embedding), answer, float(confidence),
                list(request.document_ids), model,
                getattr(usage, "prompt_tokens", 0) or 0, getattr(usage, "completion_tokens", 0) or 0,
                TTL_HOURS, json.dumps(sources or [], ensure_ascii=False),
            ))
            return cur.rowcount == 1
    except Exception:
        logger.exception("Failed to store LLM answer in the cache")
        return False


def record_hit(hit: CacheHit) -> None:
    try:
        with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE llm_response_cache SET hit_count = hit_count + 1, last_hit_at = NOW() "
                "WHERE id = %s AND company_id = %s",
                (hit.entry_id, hit.company_id),
            )
    except Exception:
        logger.exception("Failed to record LLM cache hit")


def invalidate_document(company_id: str, document_id: str) -> int:
    """Drop this company's cached answers that were built from the document."""
    try:
        with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
            cur.execute(
                "DELETE FROM llm_response_cache WHERE company_id = %s AND %s::uuid = ANY(document_ids)",
                (str(company_id), str(document_id)),
            )
            return cur.rowcount
    except Exception:
        logger.exception("Failed to invalidate cached answers for document %s", document_id)
        return 0
