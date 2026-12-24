"""Missing-policy suggestions (Pro and Max): what employees keep asking that the company's documents
don't answer, grouped by topic, so HR knows which policy to write or update next."""
import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from app.auth.user_auth import caller_profile, require_hr_admin
from app.database.crud import policy_gaps_crud
from app.database.crud.users_crud import get_user_by_id
from app.plans import POLICY_GAPS
from app.usage_limits import ensure_feature

policy_gaps_route = APIRouter(tags=["policy gaps"])

# Topics come from the conversation analysis ("annual_leave", "other", ...).
_TOPIC = re.compile(r"^\w[\w \-]{0,63}$")


def since_days(days: int | None) -> datetime | None:
    return datetime.now(timezone.utc) - timedelta(days=days) if days else None


def _company_of(current_user, feature: str) -> tuple[str, str]:
    """(company_id, user_id) of the caller, once their plan includes ``feature``."""
    profile = caller_profile(current_user, get_user_by_id)
    if not profile:
        raise HTTPException(status_code=404, detail="User not found")
    ensure_feature(profile["company_id"], feature)
    return profile["company_id"], profile["user_id"]


def _topic(topic: str) -> str:
    topic = topic.strip()
    if not _TOPIC.match(topic):
        raise HTTPException(status_code=422, detail="Unknown topic.")
    return topic


@policy_gaps_route.get("/analysis/policy-gaps")
def get_policy_gaps(
    days: int | None = Query(None, ge=1, le=3650, description="Only questions from the last N days; omit for all time."),
    current_user=Depends(require_hr_admin),
):
    company_id, _ = _company_of(current_user, POLICY_GAPS)
    return {"days": days, **policy_gaps_crud.policy_gaps(company_id, since_days(days))}


@policy_gaps_route.post("/analysis/policy-gaps/{topic}/handled")
def mark_policy_gap_handled(topic: str = Path(..., max_length=64), current_user=Depends(require_hr_admin)):
    """Hides the topic's current questions, for example once a policy covering them is uploaded.
    Questions asked afterwards bring the suggestion back."""
    company_id, user_id = _company_of(current_user, POLICY_GAPS)
    topic = _topic(topic)
    return {"topic": topic, "handled_at": policy_gaps_crud.mark_handled(company_id, topic, user_id)}


@policy_gaps_route.delete("/analysis/policy-gaps/{topic}/handled")
def reopen_policy_gap(topic: str = Path(..., max_length=64), current_user=Depends(require_hr_admin)):
    company_id, _ = _company_of(current_user, POLICY_GAPS)
    topic = _topic(topic)
    if not policy_gaps_crud.reopen(company_id, topic):
        raise HTTPException(status_code=404, detail="This topic isn't marked as handled.")
    return {"topic": topic, "reopened": True}
