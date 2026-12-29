"""
small_talk
==========

Recognizes messages that are only a greeting, thanks or goodbye ("hi", "hello chat how are you",
"thanks!", "مرحبا") and returns a short friendly reply.

Checked first by both chat endpoints (employee_assistant_route._small_talk_turn): small talk is
answered right after sign-in, before anything is embedded, searched or looked up, and never reaches
the LLM. The whole message must be small talk, so "hi, how many leave days do I get?" never matches
and goes through retrieval as usual.
"""
import re
import unicodedata

_ADDRESSEE = r"(?:\s+(?:chat|there|bot|assistant|team|all|everyone))?"
_HOW_ARE_YOU = r"(?:[\s,]+(?:how\s+are\s+you|how\s+r\s+u|how's\s+it\s+going|how\s+is\s+it\s+going)(?:\s+(?:today|doing))?)?"
_EN_GREETING = (
    r"(?:hi+|hello+|hey+|hiya|yo|greetings|good\s+(?:morning|afternoon|evening|day)"
    r"|salam|salaam|assalamu?\s*alaikum|as-salamu\s+alaykum)"
)
_EN_THANKS = r"(?:thanks?(?:\s+you)?|thank\s+you(?:\s+(?:so|very)\s+much)?|thx|ty|cheers|ok(?:ay)?(?:\s+thanks?)?)"
_EN_BYE = r"(?:bye|goodbye|good\s+bye|see\s+you|see\s+ya)"

_AR_GREETING = r"(?:مرحبا|مرحباً|اهلا|أهلا|اهلاً|أهلاً|هلا|السلام عليكم|سلام|صباح الخير|مساء الخير)"
_AR_HOW_ARE_YOU = r"(?:[\s،,]+(?:كيف حالك|كيفك|شلونك))?"
_AR_THANKS = r"(?:شكرا|شكراً|شكرا لك|شكراً لك|مشكور|يعطيك العافية)"
_AR_BYE = r"(?:مع السلامة|الى اللقاء|إلى اللقاء|باي)"

_PATTERNS = [
    (re.compile(rf"{_EN_GREETING}{_ADDRESSEE}{_HOW_ARE_YOU}"), "greeting", "en"),
    (re.compile(r"how\s+are\s+you(?:\s+doing)?(?:\s+today)?"), "greeting", "en"),
    (re.compile(rf"{_EN_THANKS}{_ADDRESSEE}"), "thanks", "en"),
    (re.compile(rf"{_EN_BYE}{_ADDRESSEE}"), "bye", "en"),
    (re.compile(rf"{_AR_GREETING}{_AR_HOW_ARE_YOU}"), "greeting", "ar"),
    (re.compile(r"كيف حالك"), "greeting", "ar"),
    (re.compile(_AR_THANKS), "thanks", "ar"),
    (re.compile(_AR_BYE), "bye", "ar"),
]

REPLIES = {
    ("greeting", "en"): (
        "Hello! I'm your company's HR assistant. Ask me about company policies, leave, benefits, "
        "IT procedures, or anything else covered in your company's documents."
    ),
    ("thanks", "en"): "You're welcome! Let me know if you have any other questions.",
    ("bye", "en"): "Goodbye! Come back any time you have a question.",
    ("greeting", "ar"): (
        "مرحباً! أنا مساعد الموارد البشرية في شركتك. يمكنك أن تسألني عن سياسات الشركة والإجازات "
        "والمزايا وإجراءات تقنية المعلومات، أو أي موضوع آخر تغطيه مستندات شركتك."
    ),
    ("thanks", "ar"): "على الرحب والسعة! أخبرني إذا كان لديك أي سؤال آخر.",
    ("bye", "ar"): "مع السلامة! يسعدني مساعدتك في أي وقت.",
}

# Small talk answers need no documents, so they are fully supported by what the assistant knows.
CONFIDENCE = 1.0


def _normalize(message: str) -> str:
    text = unicodedata.normalize("NFKC", message).casefold()
    text = re.sub(r"[!?.؟,،:;)(~*👋🙂😊]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _match(message: str) -> tuple[str, str] | None:
    text = _normalize(message)
    if not text or len(text) > 60:
        return None
    for pattern, kind, language in _PATTERNS:
        if pattern.fullmatch(text):
            return kind, language
    return None


def small_talk_kind(message: str) -> str | None:
    """"greeting", "thanks" or "bye" when the whole message is small talk, else None."""
    match = _match(message)
    return match[0] if match else None


def small_talk_reply(message: str) -> str | None:
    """The canned reply when the whole message is a greeting, thanks or goodbye, else None."""
    match = _match(message)
    return REPLIES[match] if match else None
