from datetime import datetime, timedelta, timezone

from app.auth.user_auth import caller_profile
from fastapi import APIRouter, Query
from app.database.crud.analysis_crud import get_company_analytics
from .route_services import Depends,HTTPException
from .route_services import require_hr,require_hr_admin
from ..auth.user_auth import require_hr_admin
from ..database.crud.dashboard_analysis_crud import get_dashboard_data, get_flagged_questions, recent_questions
from ..database.crud.users_crud import get_user_by_id

analysis_chat_route :APIRouter =  APIRouter(tags=['analysis'])

@analysis_chat_route.get("/analysis")
def get_analysis(
    days: int | None = Query(None, ge=1, le=3650, description="Only the last N days; omit for all time."),
    current_user = Depends(require_hr_admin),
):
    requested_user = caller_profile(current_user, get_user_by_id)
    if requested_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    company_id = requested_user["company_id"]
    since = datetime.now(timezone.utc) - timedelta(days=days) if days else None
    return get_company_analytics(company_id, since)

@analysis_chat_route.get("/analysis/flagged")
def get_flagged(current_user = Depends(require_hr_admin)):
    requested_user = caller_profile(current_user, get_user_by_id)
    if requested_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return get_flagged_questions(requested_user["company_id"])

@analysis_chat_route.get("/analysis/questions")
def get_recent_questions(
    topic: str | None = Query(None, max_length=64, description="Only questions on this topic; omit for all."),
    current_user = Depends(require_hr_admin),
):
    """The company's newest questions, for the overview's category buttons."""
    requested_user = caller_profile(current_user, get_user_by_id)
    if requested_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return {"questions": recent_questions(requested_user["company_id"], topic)}

@analysis_chat_route.post("/analysis_dashboard")
def get_dashboard_anlysis(current_user = Depends(require_hr_admin)):
    requested_user = caller_profile(current_user, get_user_by_id)
    if requested_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    company_id = requested_user["company_id"]
    return get_dashboard_data(company_id)


