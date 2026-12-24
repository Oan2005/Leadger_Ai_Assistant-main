"""The company's plan and how much of it is used (the admin "Plan & usage" page)."""
import logging

from fastapi import APIRouter, Depends, HTTPException

from app.auth.user_auth import caller_profile, require_admin, require_hr_admin
from app.database.crud import plan_crud
from app.database.crud.company_crud import get_namespace_by_company_id, is_company_owner, namespace_vector_count
from app.database.crud.users_crud import get_user_by_id
from app.plans import get_plan, plan_catalogue, plan_summary
from app.usage_limits import next_reset, today_utc

logger = logging.getLogger(__name__)

plan_route = APIRouter(tags=["plan"])


def _stored_chunks(company_id: str) -> int | None:
    """Chunks in the company's knowledge base, or None when Pinecone can't be reached."""
    try:
        found = get_namespace_by_company_id(company_id)
        if not found:
            return 0  # the company has no namespace yet
        if not found.get("success"):
            raise RuntimeError(found.get("error"))
        return namespace_vector_count(found["namespace"])
    except Exception:
        logger.exception("Storage usage unavailable for company %s", company_id)
        return None


@plan_route.get("/company/plan")
def company_plan(current_user=Depends(require_hr_admin)):
    """The company's plan and the features it includes, for HR and admins (the frontend locks
    what the plan doesn't include)."""
    profile = caller_profile(current_user, get_user_by_id)
    if not profile:
        raise HTTPException(status_code=404, detail="User not found")
    plan_key = plan_crud.get_company_plan_key(profile["company_id"])
    if plan_key is None:
        raise HTTPException(status_code=404, detail="Company not found")
    summary = plan_summary(get_plan(plan_key))
    return {"plan": summary["key"], "plan_name": summary["name"], "features": summary["features"]}


@plan_route.get("/company/usage")
def company_usage(current_user=Depends(require_admin)):
    profile = caller_profile(current_user, get_user_by_id)
    if not profile:
        raise HTTPException(status_code=404, detail="User not found")
    company_id = profile["company_id"]

    plan_key = plan_crud.get_company_plan_key(company_id)
    if plan_key is None:
        raise HTTPException(status_code=404, detail="Company not found")
    plan = get_plan(plan_key)
    members, pending = plan_crud.member_usage(company_id)

    return {
        "plan": plan.key,
        "plan_name": plan.name,
        "features": plan_summary(plan)["features"],
        "is_owner": is_company_owner(profile["user_id"], company_id),
        "questions": {
            "used": plan_crud.questions_used(company_id, today_utc()),
            "limit": plan.questions_per_day,
            "resets_at": next_reset().isoformat().replace("+00:00", "Z"),
        },
        "storage": {"used": _stored_chunks(company_id), "limit": plan.chunks},
        "members": {"used": members, "pending_invitations": pending, "limit": plan.members},
        "plans": plan_catalogue(),
    }
