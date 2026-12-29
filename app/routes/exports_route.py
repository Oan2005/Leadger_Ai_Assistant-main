"""CSV exports (Pro and Max). The PDF report is the frontend's printable page (/reports/analytics),
built from the same endpoints."""
from typing import Literal

from fastapi import APIRouter, Depends, Query

from app import audit
from app.auth.user_auth import caller_profile, require_admin, require_hr_admin
from app.database.crud import exports_crud, policy_gaps_crud
from app.database.crud.users_crud import get_user_by_id
from app.exports import csv_response
from app.plans import EXPORTS
from app.routes.policy_gaps_route import _company_of, since_days

exports_route = APIRouter(tags=["exports"])

_DAYS = Query(None, ge=1, le=3650, description="Only the last N days; omit for all time.")

QUESTION_HEADER = [
    "Asked at (UTC)", "Employee", "Role", "Question", "Answer", "Confidence", "Topic", "Department",
    "Sentiment", "Resolved", "Needs HR review", "Missing document", "From cache",
]
HR_REQUEST_HEADER = ["Asked at (UTC)", "Employee", "Email", "Question", "Status", "HR reply", "Handled by", "Handled at (UTC)"]
PEOPLE_HEADER = ["Name", "Email", "Phone", "Role", "Joined (UTC)"]
POLICY_GAP_HEADER = ["Topic", "Open questions", "People asking", "First asked (UTC)", "Last asked (UTC)", "Example questions"]


def _record(current_user, export: str, **details) -> None:
    audit.record(audit.lookup(caller_profile, current_user, get_user_by_id), "export.downloaded", details={"export": export, **details})


@exports_route.get("/exports/questions.csv")
def export_questions(
    days: int | None = _DAYS,
    which: Literal["all", "flagged", "missing"] = Query("all", alias="filter"),
    current_user=Depends(require_hr_admin),
):
    company_id, _ = _company_of(current_user, EXPORTS)
    name = {"all": "questions", "flagged": "flagged-questions", "missing": "unanswered-questions"}[which]
    response = csv_response(name, QUESTION_HEADER, exports_crud.questions(company_id, since_days(days), which))
    _record(current_user, "questions", filter=which, days=days)
    return response


@exports_route.get("/exports/policy-gaps.csv")
def export_policy_gaps(days: int | None = _DAYS, current_user=Depends(require_hr_admin)):
    company_id, _ = _company_of(current_user, EXPORTS)
    gaps = policy_gaps_crud.policy_gaps(company_id, since_days(days))["gaps"]
    rows = [
        (g["topic"], g["questions"], g["people"], g["first_asked"], g["last_asked"],
         "\n".join(s["question"] for s in g["samples"]))
        for g in gaps
    ]
    response = csv_response("missing-policies", POLICY_GAP_HEADER, rows)
    _record(current_user, "policy_gaps", days=days)
    return response


@exports_route.get("/exports/hr-requests.csv")
def export_hr_requests(days: int | None = _DAYS, current_user=Depends(require_hr_admin)):
    company_id, _ = _company_of(current_user, EXPORTS)
    response = csv_response("hr-requests", HR_REQUEST_HEADER, exports_crud.hr_requests(company_id, since_days(days)))
    _record(current_user, "hr_requests", days=days)
    return response


@exports_route.get("/exports/people.csv")
def export_people(current_user=Depends(require_admin)):
    company_id, _ = _company_of(current_user, EXPORTS)
    response = csv_response("people", PEOPLE_HEADER, exports_crud.people(company_id))
    _record(current_user, "people")
    return response
