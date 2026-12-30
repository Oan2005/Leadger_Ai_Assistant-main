"""
small_talk
==========

Recognizes messages that are only a greeting, thanks or goodbye ("hi", "hello chat how are you",
"thanks!", "مرحبا"), a question about the assistant itself ("who are you?", "شو بتقدر تعمل؟") or an
opening without the question yet ("can I ask you a question?", "عندي سؤال"), and returns a short
friendly reply.

Checked first by both chat endpoints (employee_assistant_route._small_talk_turn): small talk is
answered right after sign-in, before anything is embedded, searched or looked up, and never reaches
the LLM. The whole message must be small talk, so "hi, how many leave days do I get?" never matches
and goes through retrieval as usual.
"""
import re
import unicodedata

_ADDRESSEE = r"(?:\s+(?:chat|there|bot|bro|assistant|team|all|everyone))?"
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

# About the assistant itself. "you" must be the assistant: "who are you hiring" is a question.
_EN_ABOUT = (
    r"(?:who\s+(?:are|r)\s+(?:you|u)|what\s+are\s+you|what(?:'s|\s+is)\s+your\s+name|who\s+am\s+i\s+(?:talking|speaking)\s+(?:to|with)"
    r"|what\s+(?:can|do)\s+you\s+do(?:\s+for\s+me)?|what\s+can\s+(?:i|you)\s+(?:ask|answer)(?:\s+you)?"
    r"|how\s+(?:can|do)\s+you\s+help(?:\s+me)?|what\s+can\s+you\s+help(?:\s+me)?\s+with|how\s+do\s+you\s+work"
    r"|are\s+you\s+(?:an?\s+)?(?:real(?:\s+person)?|person|human|bot|robot|ai|chatbot)"
    r"|(?:please\s+)?(?:can\s+you\s+)?(?:introduce\s+yourself"
    r"|(?:tell\s+me|talk)(?:\s+(?:a\s+(?:bit|little)|more|brief|breif|briefly))?\s+about\s+(?:yourself|you)))"
)
# Asking to ask, or for help with nothing named yet.
_EN_OPENING = (
    r"(?:(?:can|could|may)\s+i\s+(?:please\s+)?ask(?:\s+you)?(?:\s+(?:a|some|one))?(?:\s+(?:question|questions|something))?"
    r"|(?:i\s+have|i've\s+got|i\s+got)\s+(?:(?:a|some)\s+)?questions?|(?:quick\s+)?question"
    r"|(?:i\s+want|i\s+would\s+like|i'd\s+like)\s+to\s+ask(?:\s+you)?(?:\s+(?:a|some))?(?:\s+(?:questions?|something))?"
    r"|(?:can|could)\s+you\s+(?:please\s+)?help(?:\s+me)?|(?:i\s+need\s+)?(?:some\s+)?help(?:\s+me)?)(?:\s+please)?"
)

_AR_ABOUT = (
    r"(?:(?:من|مين)\s+(?:انت|انتي|حضرتك)|(?:انت|انتي)\s+(?:مين|من)|(?:ما|ما هو|شو|وش|ايش)\s+اسمك"
    r"|(?:ماذا|ما الذي)\s+(?:تستطيع|يمكنك|تقدر)(?:\s+ان)?\s+(?:تفعل|تفعله|تقدم)|ماذا\s+تفعل"
    r"|(?:شو|وش|ايش)\s+(?:بتقدر|تقدر)\s+(?:تعمل|تسوي|تساعدني)|(?:شو|وش)\s+بتعمل"
    r"|(?:كيف|بماذا|بم)\s+(?:يمكنك\s+(?:ان\s+)?(?:مساعدتي|تساعدني)|تساعدني|بتساعدني|تقدر\s+تساعدني)"
    r"|هل\s+(?:انت|انتي)\s+(?:روبوت|انسان|بشر|شخص حقيقي|ذكاء اصطناعي)"
    r"|(?:عرفني\s+(?:بنفسك|على نفسك|عن نفسك)|عرف\s+(?:بنفسك|عن نفسك)|(?:احكي|احك)\s*لي\s+عن\s+نفسك|حدثني\s+عن\s+نفسك))"
)
_AR_OPENING = (
    r"(?:(?:هل\s+)?(?:يمكنني|ممكن|بقدر|اقدر|استطيع|اريد|بدي|ابي|ابغى)(?:\s+ان)?\s+(?:اسال|اسالك|سؤالك|اطرح)(?:\s+عليك)?(?:\s+سؤالا?)?"
    r"|(?:عندي|لدي|ممكن)\s+(?:سؤال|اسئلة)|سؤال"
    r"|(?:احتاج|محتاج|محتاجة|اريد|بدي)(?:\s+(?:الى|ل))?\s+(?:مساعدة|المساعدة|مساعدتك)|(?:ساعدني|مساعدة)"
    r"|(?:هل\s+)?(?:يمكنك|بتقدر|تقدر|ممكن)(?:\s+ان)?\s+(?:مساعدتي|تساعدني))(?:\s+(?:من فضلك|لو سمحت))?"
)
# "hello, who are you?"
_EN_HELLO = rf"(?:{_EN_GREETING}{_ADDRESSEE}\s+)?"
_AR_HELLO = rf"(?:{_AR_GREETING}\s+)?"

_PATTERNS = [
    (re.compile(rf"{_EN_GREETING}{_ADDRESSEE}{_HOW_ARE_YOU}"), "greeting", "en"),
    (re.compile(r"how\s+are\s+you(?:\s+doing)?(?:\s+today)?"), "greeting", "en"),
    (re.compile(rf"{_EN_THANKS}{_ADDRESSEE}"), "thanks", "en"),
    (re.compile(rf"{_EN_BYE}{_ADDRESSEE}"), "bye", "en"),
    (re.compile(rf"{_AR_GREETING}{_AR_HOW_ARE_YOU}"), "greeting", "ar"),
    (re.compile(r"كيف حالك"), "greeting", "ar"),
    (re.compile(_AR_THANKS), "thanks", "ar"),
    (re.compile(_AR_BYE), "bye", "ar"),
    (re.compile(rf"{_EN_HELLO}{_EN_ABOUT}"), "about", "en"),
    (re.compile(rf"{_EN_HELLO}{_EN_OPENING}"), "opening", "en"),
    (re.compile(rf"{_AR_HELLO}{_AR_ABOUT}"), "about", "ar"),
    (re.compile(rf"{_AR_HELLO}{_AR_OPENING}"), "opening", "ar"),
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
    ("about", "en"): (
        "I'm your company's HR assistant. I'm an AI, not a person, and I answer from the documents your "
        "company has uploaded, such as its policies on leave, benefits and expenses. Ask me in English or "
        "Arabic. If I can't find the answer in those documents, I'll say so and point you to HR."
    ),
    ("opening", "en"): (
        "Of course! What would you like to know? You can ask about leave, benefits, company policies, or "
        "anything else covered in your company's documents."
    ),
    ("about", "ar"): (
        "أنا مساعد الموارد البشرية في شركتك. أنا برنامج ذكاء اصطناعي ولست شخصاً، وأجيب من المستندات التي "
        "رفعتها شركتك، مثل سياسات الإجازات والمزايا والمصاريف. يمكنك أن تسألني بالعربية أو الإنجليزية. "
        "وإذا لم أجد الإجابة في هذه المستندات، فسأخبرك بذلك وأوجّهك إلى قسم الموارد البشرية."
    ),
    ("opening", "ar"): (
        "بالتأكيد! ما الذي تود معرفته؟ يمكنك أن تسأل عن الإجازات أو المزايا أو سياسات الشركة، أو أي موضوع "
        "آخر تغطيه مستندات شركتك."
    ),
}

# Small talk answers need no documents, so they are fully supported by what the assistant knows.
CONFIDENCE = 1.0


def _normalize(message: str) -> str:
    text = unicodedata.normalize("NFKC", message).casefold().replace("’", "'")
    text = re.sub(r"[\u064B-\u0652\u0640]", "", text)  # Arabic vowel marks and stretching
    text = re.sub(r"[أإآ]", "ا", text)  # typed with or without the hamza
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
    """"greeting", "thanks", "bye", "about" or "opening" when the whole message is small talk, else None."""
    match = _match(message)
    return match[0] if match else None


def small_talk_reply(message: str) -> str | None:
    """The canned reply when the whole message is small talk, else None."""
    match = _match(message)
    return REPLIES[match] if match else None
