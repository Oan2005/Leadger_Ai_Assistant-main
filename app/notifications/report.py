"""What goes into the weekly HR report: last week's questions, the missing policies they revealed, HR
requests still waiting, and documents due for review."""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from app.database.crud import notifications_crud, policy_gaps_crud
from app.notifications import schedule

# The report lists this many missing-policy topics and documents; the links show the rest.
GAP_TOPICS = 3
DOCUMENTS = 5


@dataclass
class WeeklyReport:
    company_name: str
    first_day: date          # the period's first and last local days, both included
    last_day: date
    today: date              # the local date the report is for (its send day)
    questions: int = 0
    previous_questions: int = 0
    people: int = 0
    unresolved: int = 0
    hr_review: int = 0
    topics: list[dict] = field(default_factory=list)       # [{topic, questions}], most asked first
    gaps: list[dict] = field(default_factory=list)         # [{topic, questions, example}]
    gap_topics: int = 0                                    # all topics with unanswered questions
    open_requests: int = 0
    oldest_open_request: datetime | None = None
    documents: list[dict] = field(default_factory=list)    # [{filename, review_by}], due soonest first
    more_documents: int = 0

    def has_news_for(self, role: str) -> bool:
        """Whether the report says anything to this person: documents only concern admins."""
        return bool(self.questions or self.open_requests or (role == "admin" and self.documents))


def build_weekly_report(company: dict, send_day: date, tz) -> WeeklyReport:
    """The report a company gets on ``send_day`` (a local date in ``tz``)."""
    start, end = schedule.report_period(send_day, tz)
    numbers = notifications_crud.weekly_numbers(company["company_id"], start, end)
    gaps = policy_gaps_crud.policy_gaps(company["company_id"], since=start, until=end, samples=1)["gaps"]
    documents = notifications_crud.documents_for_review(company["company_id"], send_day)
    return WeeklyReport(
        company_name=company["company_name"],
        first_day=send_day - timedelta(days=schedule.REPORT_DAYS),
        last_day=send_day - timedelta(days=1),
        today=send_day,
        questions=numbers["questions"],
        previous_questions=numbers["previous_questions"],
        people=numbers["people"],
        unresolved=numbers["unresolved"],
        hr_review=numbers["hr_review"],
        topics=numbers["topics"],
        gaps=[{"topic": g["topic"], "questions": g["questions"],
               "example": g["samples"][0]["question"] if g["samples"] else None} for g in gaps[:GAP_TOPICS]],
        gap_topics=len(gaps),
        open_requests=numbers["open_requests"],
        oldest_open_request=numbers["oldest_open_request"],
        documents=[{"filename": d["filename"], "review_by": d["review_by"]} for d in documents[:DOCUMENTS]],
        more_documents=max(0, len(documents) - DOCUMENTS),
    )
