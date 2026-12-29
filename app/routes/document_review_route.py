"""Document review dates (Pro and Max): when each policy should next be checked, and marking it
reviewed. Admins get a reminder email 30 days before the date and once it's reached
(app/notifications/runner.py)."""
import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import audit
from app.auth.user_auth import caller_profile, require_admin
from app.database.crud import notifications_crud
from app.database.crud.documents_crud import _utc_iso, get_filename
from app.database.crud.users_crud import get_user_by_id
from app.notifications import schedule
from app.plans import REVIEW_REMINDERS
from app.usage_limits import ensure_feature

document_review_route = APIRouter(tags=["documents"])

# Review dates can't be set absurdly far out (typos like 2205).
MAX_YEARS_AHEAD = 10


def _admin(current_user) -> dict:
    profile = caller_profile(current_user, get_user_by_id)
    if not profile:
        raise HTTPException(status_code=404, detail="User not found")
    ensure_feature(profile["company_id"], REVIEW_REMINDERS)
    return profile


def _admin_company(current_user) -> tuple[str, str]:
    profile = _admin(current_user)
    return profile["company_id"], profile["user_id"]


def _record(actor: dict, action: str, row: dict | None, details: dict) -> None:
    if row is None:
        return
    try:
        filename = get_filename(actor["company_id"], row["document_id"])
    except Exception:
        filename = None
    audit.record(actor, action, target_type="document", target_id=row["document_id"], target_label=filename,
                 details=details)


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _check_date(review_by: date | None) -> None:
    if review_by and review_by > _today() + timedelta(days=365 * MAX_YEARS_AHEAD):
        raise HTTPException(status_code=422, detail=f"Choose a review date within {MAX_YEARS_AHEAD} years.")


def _response(row: dict | None) -> dict:
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return {
        "document_id": row["document_id"],
        "review_by": row["review_by"].isoformat() if row["review_by"] else None,
        "reviewed_at": _utc_iso(row["reviewed_at"]),
        "reviewed_by": row["reviewed_by"],
    }


class ReviewDate(BaseModel):
    review_by: date | None = Field(..., description="The next review date; null for none.")


@document_review_route.put("/documents/{document_id}/review-date")
def set_review_date(document_id: uuid.UUID, body: ReviewDate, current_user=Depends(require_admin)):
    profile = _admin(current_user)
    _check_date(body.review_by)
    row = notifications_crud.set_review_date(profile["company_id"], str(document_id), body.review_by)
    response = _response(row)
    _record(profile, "document.review_date_set", row, {"review_by": response["review_by"]})
    return response


class Reviewed(BaseModel):
    next_review_months: int | None = Field(12, ge=1, le=12 * MAX_YEARS_AHEAD,
                                           description="When to review it again; null for no next date.")


@document_review_route.post("/documents/{document_id}/reviewed")
def mark_reviewed(document_id: uuid.UUID, body: Reviewed | None = None, current_user=Depends(require_admin)):
    """Records that the caller checked the document today; its next review is ``next_review_months``
    from now (a year by default)."""
    profile = _admin(current_user)
    months = (body or Reviewed()).next_review_months
    next_review = schedule.add_months(_today(), months) if months else None
    row = notifications_crud.mark_reviewed(profile["company_id"], str(document_id), profile["user_id"], next_review)
    response = _response(row)
    _record(profile, "document.reviewed", row, {"next_review": response["review_by"]})
    return response
