"""Wording of the scheduled emails in English and Arabic, with dates and topic names in each.

Each person gets emails in the language they last used the app in (notification_settings.language).
Arabic phrasing puts counts after a label ("الأسئلة المطروحة: 12") to avoid number agreement.
The topic names match the app's (frontend/src/lib/i18n/ar.ts, "Analysis labels").
"""
from datetime import date

LANGUAGES = ("en", "ar")

_TEXTS: dict[str, dict[str, str]] = {
    # Weekly report
    "weekly.subject": {"en": "Weekly HR report · {company} · {period}",
                       # Company last in Arabic: a Latin name before the dates would pull "14" into it.
                       "ar": "التقرير الأسبوعي للموارد البشرية · {period} · {company}"},
    "weekly.preheader": {"en": "Questions: {questions}. Missing policies: {gaps}. Requests waiting: {requests}.",
                         "ar": "الأسئلة: {questions}. السياسات الناقصة: {gaps}. الطلبات المنتظرة: {requests}."},
    "weekly.title": {"en": "Weekly report", "ar": "التقرير الأسبوعي"},
    "kpi.questions": {"en": "Questions asked", "ar": "الأسئلة المطروحة"},
    "kpi.people": {"en": "Employees asking", "ar": "الموظفون السائلون"},
    "kpi.unresolved": {"en": "Unresolved", "ar": "لم تُحل"},
    "kpi.hr_review": {"en": "Flagged for HR review", "ar": "محددة لمراجعة الموارد البشرية"},
    "change.up": {"en": "up {pct}% on last week", "ar": "بزيادة {pct}% عن الأسبوع الماضي"},
    "change.down": {"en": "down {pct}% on last week", "ar": "بانخفاض {pct}% عن الأسبوع الماضي"},
    "change.same": {"en": "same as last week", "ar": "مثل الأسبوع الماضي"},
    "change.new": {"en": "none the week before", "ar": "لا أسئلة في الأسبوع السابق"},
    "weekly.quiet": {"en": "No one asked the assistant a question this week.",
                     "ar": "لم يطرح أحد سؤالاً على المساعد هذا الأسبوع."},
    "topics.title": {"en": "What employees asked about", "ar": "ما سأل عنه الموظفون"},
    "gaps.title": {"en": "Missing policies", "ar": "السياسات الناقصة"},
    "gaps.intro": {"en": "Topics your documents couldn’t answer this week.",
                   "ar": "مواضيع لم تجد مستنداتك إجابة عنها هذا الأسبوع."},
    "gaps.none": {"en": "Every question this week was answered from your documents.",
                  "ar": "تمت الإجابة عن كل أسئلة هذا الأسبوع من مستنداتك."},
    "gaps.count.one": {"en": "1 unanswered question", "ar": "الأسئلة دون إجابة: 1"},
    "gaps.count.many": {"en": "{n} unanswered questions", "ar": "الأسئلة دون إجابة: {n}"},
    "gaps.example": {"en": "For example: “{question}”", "ar": "مثال: «{question}»"},
    "gaps.link": {"en": "See all missing policies", "ar": "عرض كل السياسات الناقصة"},
    "inbox.title": {"en": "HR inbox", "ar": "صندوق الموارد البشرية"},
    "inbox.waiting.one": {"en": "1 request is waiting for a reply, since {date}.",
                          "ar": "طلب واحد ينتظر الرد منذ {date}."},
    "inbox.waiting.many": {"en": "{n} requests are waiting for a reply, the oldest since {date}.",
                           "ar": "طلبات تنتظر الرد: {n}، أقدمها منذ {date}."},
    "inbox.none": {"en": "No requests are waiting for a reply.", "ar": "لا توجد طلبات تنتظر الرد."},
    "inbox.link": {"en": "Open the HR inbox", "ar": "فتح صندوق الموارد البشرية"},
    "docs.title": {"en": "Documents to review", "ar": "مستندات تحتاج إلى مراجعة"},
    "docs.overdue": {"en": "review was due {date}", "ar": "كان موعد مراجعته {date}"},
    "docs.due": {"en": "review by {date}", "ar": "يُراجَع قبل {date}"},
    "docs.more.one": {"en": "and 1 more", "ar": "ومستند آخر"},
    "docs.more.many": {"en": "and {n} more", "ar": "ومستندات أخرى: {n}"},
    "docs.link": {"en": "Open documents", "ar": "فتح المستندات"},
    "weekly.button": {"en": "Open Leadger", "ar": "فتح Leadger"},
    "weekly.note": {"en": "Topics and flags are classified automatically and may contain mistakes.",
                    "ar": "تُصنَّف المواضيع والتنبيهات تلقائيًا وقد تحتوي على أخطاء."},
    "weekly.footer": {"en": "You get this email because you’re {role} at {company}. To stop it, turn off the weekly report in {profile}.",
                      "ar": "تصلك هذه الرسالة لأنك {role} في {company}. لإيقافها، أوقف التقرير الأسبوعي من {profile}."},
    "role.admin": {"en": "an administrator", "ar": "مسؤول"},
    "role.hr": {"en": "in HR", "ar": "من فريق الموارد البشرية"},
    "profile": {"en": "your profile", "ar": "ملفك الشخصي"},
    "other_topics": {"en": "Other topics", "ar": "مواضيع أخرى"},

    # Review reminders
    "review.subject.one": {"en": "Review reminder: 1 document · {company}",
                           "ar": "تذكير بمراجعة مستند · {company}"},
    "review.subject.many": {"en": "Review reminder: {n} documents · {company}",
                            "ar": "تذكير بمراجعة المستندات ({n}) · {company}"},
    "review.preheader": {"en": "Documents in Leadger have reached their review date, or will soon.",
                         "ar": "مستندات في Leadger حان موعد مراجعتها، أو سيحين قريبًا."},
    "review.title": {"en": "Documents due for review", "ar": "مستندات حان موعد مراجعتها"},
    "review.intro": {"en": "Policies change over time. These documents have reached their review date, or will within {days} days.",
                     "ar": "تتغير السياسات مع الوقت. هذه المستندات حان موعد مراجعتها، أو سيحين خلال {days} يومًا."},
    "review.overdue": {"en": "Review date reached", "ar": "حان موعد المراجعة"},
    "review.due_soon": {"en": "Coming up", "ar": "قريبًا"},
    "review.row": {"en": "review date {date}", "ar": "موعد المراجعة {date}"},
    "review.outro": {"en": "In Leadger, mark each one as reviewed, set a new review date, or upload an updated version.",
                     "ar": "في Leadger، علِّم كل مستند كمُراجَع، أو حدّد له موعد مراجعة جديدًا، أو ارفع نسخة محدّثة منه."},
    "review.button": {"en": "Review documents", "ar": "مراجعة المستندات"},
    "review.footer": {"en": "You get this email because you’re an administrator at {company}. To stop review reminders, turn them off in {profile}.",
                      "ar": "تصلك هذه الرسالة لأنك مسؤول في {company}. لإيقاف تذكيرات المراجعة، أوقفها من {profile}."},
}

_MONTHS = {
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "ar": ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"),
}

_TOPICS_AR = {
    "annual_leave": "الإجازة السنوية", "sick_leave": "الإجازة المرضية", "maternity_leave": "إجازة الأمومة",
    "paternity_leave": "إجازة الأبوة", "vacation": "العطلات", "attendance": "الحضور",
    "working_hours": "ساعات العمل", "overtime": "العمل الإضافي", "salary": "الراتب", "payroll": "كشوف الرواتب",
    "bonus": "المكافآت", "benefits": "المزايا", "insurance": "التأمين", "recruitment": "التوظيف",
    "resignation": "الاستقالة", "termination": "إنهاء الخدمة", "promotion": "الترقية", "performance": "الأداء",
    "employee_contract": "عقد الموظف", "remote_work": "العمل عن بُعد", "company_policy": "سياسة الشركة",
    "it_support": "الدعم التقني", "expense": "المصروفات", "travel": "السفر", "other": "أخرى",
}


def language(lang: str | None) -> str:
    return lang if lang in LANGUAGES else "en"


def text(key: str, lang: str, **values) -> str:
    template = _TEXTS[key][language(lang)]
    return template.format(**values) if values else template


def plural(key: str, n: int, lang: str, **values) -> str:
    """``key``.one for 1, ``key``.many otherwise ({n} is filled in)."""
    return text(f"{key}.one" if n == 1 else f"{key}.many", lang, n=n, **values)


def day(value: date, lang: str, year: bool = False) -> str:
    """Dec 15 (Dec 15, 2026) / 15 ديسمبر (15 ديسمبر 2026)."""
    month = _MONTHS[language(lang)][value.month - 1]
    if language(lang) == "ar":
        return f"{value.day} {month}" + (f" {value.year}" if year else "")
    return f"{month} {value.day}" + (f", {value.year}" if year else "")


def period(first: date, last: date, lang: str) -> str:
    """The days a report covers, both included: Dec 15 – Dec 21, 2026."""
    return f"{day(first, lang)} – {day(last, lang, year=True)}"


def topic(name: str | None, lang: str, other_key: str = "other_topics") -> str:
    """A topic as the app shows it: "annual_leave" is "Annual leave" / "الإجازة السنوية"."""
    name = (name or "other").strip()
    if name == "other":
        return text(other_key, lang)
    if language(lang) == "ar" and name in _TOPICS_AR:
        return _TOPICS_AR[name]
    words = name.replace("_", " ").strip()
    return words[:1].upper() + words[1:]
