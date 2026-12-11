"""
follow_up
=========

Conversation history. A follow-up such as "what about maternity?" or "and how do I request it?"
retrieves nothing useful on its own, so when the client sends the previous turns, one short LLM
call rewrites the question into a standalone one ("how long is maternity leave?"). Retrieval, the
answer prompt and the answer cache then all work on that standalone question.

The history comes from the client and is used only here: the answer prompt never sees it, so a
made-up history can steer which question gets answered, nothing more than typing that question
would, and cached answers stay valid for everyone.
"""

import logging
import time

from app.RAG.vector_database.llm_response.LLM_client import client

logger = logging.getLogger(__name__)

MAX_TURNS = 3            # previous question/answer pairs used
MAX_QUESTION_CHARS = 500
MAX_ANSWER_CHARS = 600   # older answers matter for their topic, not their detail
_MAX_REWRITE_CHARS = 400

_MODEL = "google/gemini-2.5-flash-lite"
# No "reasoning" setting: flash-lite doesn't reason by default, and {"enabled": false} made
# OpenRouter reject some requests outright ("Reasoning is mandatory for this endpoint", 5 of 36).
_EXTRA_BODY = {"models": [_MODEL, "openai/gpt-5-mini"]}
# A rewrite must be quick: past this, answering the question as asked beats waiting.
_client = client.with_options(timeout=8.0, max_retries=1)

_SYSTEM = """You rewrite an employee's latest message to an HR/IT assistant so it can be understood
without the conversation before it.

Rules:
- If the latest message depends on the conversation (pronouns like "it", "that", "they";
  "what about X"; "and for Y?"; "explain more"; "in Arabic please"), rewrite it as one standalone
  question that names the topic explicitly.
- If it is already understandable on its own, or changes topic, return it unchanged.
- Keep the language of the latest message (Arabic stays Arabic, English stays English).
- Never answer the question, never add facts or details that the employee did not ask about.
- Output only the rewritten question, with no quotes or explanation."""


def clean_history(history) -> list[tuple[str, str]]:
    """The last MAX_TURNS (question, answer) pairs, trimmed. Anything malformed is skipped."""
    pairs = []
    for turn in history or []:
        question = getattr(turn, "question", None)
        answer = getattr(turn, "answer", None)
        if isinstance(turn, dict):
            question, answer = turn.get("question"), turn.get("answer")
        if not isinstance(question, str) or not question.strip():
            continue
        answer = answer if isinstance(answer, str) else ""
        pairs.append((question.strip()[:MAX_QUESTION_CHARS], answer.strip()[:MAX_ANSWER_CHARS]))
    return pairs[-MAX_TURNS:]


def _messages(question: str, pairs: list[tuple[str, str]]) -> list[dict]:
    transcript = "\n\n".join(f"Employee: {q}\nAssistant: {a}" for q, a in pairs)
    return [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": f"Conversation so far:\n{transcript}\n\nLatest message:\n{question}"},
    ]


def standalone_question(question: str, history) -> str:
    """The question to retrieve and answer with. Unchanged without history, or when the rewrite
    fails or looks wrong: a missed follow-up costs a weaker answer, never an error."""
    pairs = clean_history(history)
    if not pairs:
        return question
    started = time.perf_counter()
    try:
        response = _client.chat.completions.create(
            model=_MODEL,
            messages=_messages(question, pairs),
            extra_body=_EXTRA_BODY,
            temperature=0,
            max_tokens=120,
        )
        rewritten = (response.choices[0].message.content or "").strip().strip('"').strip()
    except Exception:
        logger.exception("Follow-up rewrite failed; using the question as asked")
        return question
    if not rewritten or len(rewritten) > max(_MAX_REWRITE_CHARS, 3 * len(question)):
        logger.warning("Follow-up rewrite rejected (%d chars); using the question as asked", len(rewritten))
        return question
    logger.info("Follow-up rewrite in %.0f ms", (time.perf_counter() - started) * 1000)
    return rewritten
