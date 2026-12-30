"""
Asking the assistant from a chat app
====================================

The part every chat app shares: who wrote, may they ask, and what is the answer. A question goes
through the website's own chat endpoint (employee_chat) as that member, so document access, approved
answers, limits, and what HR sees are the same as on the website.

The chat app only vouches for an email address. It must be one the app confirmed, in the workspace
the company connected; find_member() then matches it to a member of that company and no other.
"""
import logging
import time
import uuid
from dataclasses import dataclass, field

from fastapi import HTTPException

from app.RAG.language import ARABIC, ENGLISH, reply_language
from app.auth.user_auth import AuthenticatedUser
from app.database.crud import chat_app_crud
from app.features.invitation.routes import APP_BASE_URL
from app.plans import get_plan
from app.rate_limit import check_chat
from app.routes.employee_assistant_route import ChatContext, PreviousTurn, employee_chat
from app.usage_limits import limits_enabled

logger = logging.getLogger(__name__)

MAX_QUESTION_CHARS = 1000  # as on the website
# A question may refer to the turns before it for this long; after that it starts a new subject.
FOLLOW_UP_MINUTES = 30
_FOLLOW_UP_TURNS = 3
# Below this the website offers "Ask HR" too.
LOW_CONFIDENCE = 0.4

_SESSIONS = uuid.UUID("6f0c1c5e-3f0e-4c52-9a43-0c7e6b0f6a11")

TEXTS = {
    "looking": {
        ENGLISH: "Looking through your company's documents…",
        ARABIC: "أبحث في مستندات شركتك…",
    },
    "unknown_person": {
        ENGLISH: "I can't match you to a Leadger account. I know people by their email address, so the one on your "
                 "profile here must be confirmed and the same as in Leadger. Ask your administrator to invite you.",
        ARABIC: "لم أتمكن من ربطك بحساب في Leadger. أتعرّف على الأشخاص من بريدهم الإلكتروني، لذا يجب أن يكون البريد في "
                "ملفك هنا مؤكدًا ومطابقًا للبريد المسجّل في Leadger. اطلب من المسؤول دعوتك.",
    },
    "plan": {
        ENGLISH: "Your company's Leadger plan doesn't include asking from here. You can still ask on the website: {url}",
        ARABIC: "لا تتضمن خطة شركتك في Leadger طرح الأسئلة من هنا. يمكنك الاستمرار في السؤال عبر الموقع: {url}",
    },
    "too_long": {
        ENGLISH: "That message is too long for me. Please ask in fewer than {n} characters.",
        ARABIC: "هذه الرسالة طويلة جدًا. يرجى طرح السؤال في أقل من {n} حرف.",
    },
    "text_only": {
        ENGLISH: "I can only read text messages. Please type your question.",
        ARABIC: "يمكنني قراءة الرسائل النصية فقط. يرجى كتابة سؤالك.",
    },
    "ask_privately": {
        ENGLISH: "I only answer in private, because some answers are just for you. Send me a direct message with your question.",
        ARABIC: "أجيب في الرسائل الخاصة فقط، لأن بعض الإجابات تخصّك وحدك. أرسل لي سؤالك في رسالة مباشرة.",
    },
    "daily_limit": {
        ENGLISH: "Your company has used all its questions for today. Please try again tomorrow.",
        ARABIC: "استخدمت شركتك جميع أسئلتها لهذا اليوم. يرجى المحاولة غدًا.",
    },
    "slow_down": {
        ENGLISH: "You've asked a lot of questions in a short time. Please try again a little later.",
        ARABIC: "لقد طرحت أسئلة كثيرة في وقت قصير. يرجى المحاولة بعد قليل.",
    },
    "failed": {
        ENGLISH: "Something went wrong while preparing an answer. Please try again.",
        ARABIC: "حدث خطأ أثناء إعداد الإجابة. يرجى المحاولة مرة أخرى.",
    },
    "sources": {ENGLISH: "Sources", ARABIC: "المصادر"},
    "approved": {ENGLISH: "Answer approved by HR", ARABIC: "إجابة معتمدة من الموارد البشرية"},
    "check_with_hr": {
        ENGLISH: "The documents don't fully support this answer, so check it with HR.",
        ARABIC: "لا تدعم المستندات هذه الإجابة بالكامل، لذا تأكد منها مع الموارد البشرية.",
    },
    "open_leadger": {ENGLISH: "Open Leadger", ARABIC: "فتح Leadger"},
}


def text(key: str, language: str, **values) -> str:
    return TEXTS[key][language].format(**values)


@dataclass(frozen=True)
class Reply:
    """What to send back. ``notes`` go under the answer in small print; ``link`` adds a way to Leadger."""
    text: str
    language: str
    sources: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    link: bool = False


def assistant_url() -> str:
    return f"{APP_BASE_URL}/assistant"


def plan_includes(plan_key: str | None, feature: str) -> bool:
    return not limits_enabled() or get_plan(plan_key).has(feature)


def find_member(company_id: str, email: str | None) -> AuthenticatedUser | None:
    """The company's member with this confirmed email, as the chat endpoint expects its caller."""
    member = chat_app_crud.member_by_email(company_id, email) if email and email.strip() else None
    if member is None:
        return None
    profile = member["profile"]
    return AuthenticatedUser(id=str(profile["user_id"]), session_id="chat-app", email=profile["email"],
                             namespace=member["namespace"], _profile=profile)


def session_for(*parts) -> str:
    """The same conversation id every time for the same chat (app, workspace, channel, thread...)."""
    return str(uuid.uuid5(_SESSIONS, "/".join(str(p or "") for p in parts)))


def _history(member: AuthenticatedUser, session_id: str) -> ChatContext | None:
    try:
        turns = chat_app_crud.recent_turns(member.company_id, member.id, session_id, FOLLOW_UP_MINUTES, _FOLLOW_UP_TURNS)
    except Exception:
        # The question is still answered, just without what came before it.
        logger.exception("Could not read the earlier turns of session %s", session_id)
        return None
    return ChatContext(history=[PreviousTurn(question=t["question"][:4000], answer=(t["answer"] or "")[:20000])
                                for t in turns]) if turns else None


def ask(member: AuthenticatedUser, question: str, session_id: str) -> Reply:
    """The assistant's reply to a member's question. Never raises: a refusal or failure is a reply too."""
    started = time.perf_counter()
    language = reply_language(question)
    if len(question) > MAX_QUESTION_CHARS:
        return Reply(text("too_long", language, n=MAX_QUESTION_CHARS), language)
    try:
        check_chat(member.id)
    except HTTPException:
        return Reply(text("slow_down", language), language)
    try:
        answer = employee_chat(question=question, session_id=session_id, started=started, question_vector=None,
                               current_user=member, _rate_limit=None, context=_history(member, session_id))
    except HTTPException as e:
        if isinstance(e.detail, dict) and e.detail.get("code") == "daily_question_limit":
            return Reply(text("daily_limit", language), language)
        logger.warning("A chat app question was refused: %s", e.status_code)
        return Reply(text("failed", language), language)
    except Exception:
        logger.exception("A chat app question failed")
        return Reply(text("failed", language), language)

    sources = list(dict.fromkeys(s["filename"] for s in answer.get("sources") or [] if s.get("filename")))
    low = answer["confidence"] < LOW_CONFIDENCE
    notes = []
    if answer.get("approved"):
        notes.append(text("approved", language))
    elif low and sources:
        notes.append(text("check_with_hr", language))
    return Reply(answer["answer"], language, sources=sources, notes=notes, link=low)
