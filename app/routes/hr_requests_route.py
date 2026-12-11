"""HR escalation: an employee sends a question to their company's HR, and HR or an admin replies.

Employees file requests and see their own. HR and admins see the whole company queue and
answer or close requests. The company always comes from the signed-in user's own record, never
from the request, so one company never sees or handles another company's requests.

Requests are filed by the employee, never automatically: a question can be personal, so the
employee decides whether HR sees it (and HR sees who asked).
"""
import logging
from typing import Literal
from uuid import UUID

from app.rate_limit import limit_hr_request
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.auth.user_auth import caller_profile, get_current_user, require_hr_admin
from app.database.crud import hr_requests_crud as crud
from app.database.crud.users_crud import get_user_by_id

logger = logging.getLogger(__name__)
hr_requests_route = APIRouter(tags=["hr requests"])

_UNAVAILABLE = "HR requests are unavailable right now. Please try again."
_HANDLE_REFUSED = {
    crud.HandleOutcome.NOT_FOUND: (404, "Request not found."),
    crud.HandleOutcome.NOT_OPEN: (409, "This request has already been handled."),
}


def _stripped(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be empty")
    return value


class NewRequest(BaseModel):
    question: str = Field(max_length=4000)
    # The chat turn the question came from (``conversation_id`` in the chat response), if any.
    conversation_id: UUID | None = None

    _question = field_validator("question")(_stripped)


class Reply(BaseModel):
    reply: str = Field(max_length=8000)

    _reply = field_validator("reply")(_stripped)


def _caller(current_user) -> tuple[str, str]:
    profile = caller_profile(current_user, get_user_by_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return str(profile["company_id"]), str(profile["user_id"])


@hr_requests_route.post("/hr-requests", status_code=201, dependencies=[Depends(limit_hr_request)])
def file_request(body: NewRequest, current_user=Depends(get_current_user)):
    company_id, user_id = _caller(current_user)
    conversation_id = str(body.conversation_id) if body.conversation_id else None
    try:
        request, created = crud.create_request(company_id, user_id, body.question, conversation_id)
    except PermissionError:
        raise HTTPException(status_code=409, detail="This answer has already been sent to HR.")
    except Exception:
        logger.exception("Failed to file an HR request for user %s", user_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    if created:
        logger.info("HR request %s filed in company %s", request["request_id"], company_id)
    return {"request": request, "created": created}


@hr_requests_route.get("/hr-requests/mine")
def my_requests(current_user=Depends(get_current_user)):
    company_id, user_id = _caller(current_user)
    try:
        return {"requests": crud.list_for_asker(company_id, user_id)}
    except Exception:
        logger.exception("Failed to list HR requests for user %s", user_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)


@hr_requests_route.get("/hr-requests")
def company_queue(
    status: Literal["open", "answered", "closed"] | None = None,
    current_user=Depends(require_hr_admin),
):
    company_id, _ = _caller(current_user)
    try:
        return {"requests": crud.list_for_company(company_id, status), "open_count": crud.count_open(company_id)}
    except Exception:
        logger.exception("Failed to list HR requests for company %s", company_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)


def _handle(request_id: UUID, current_user, reply: str | None):
    company_id, handler_id = _caller(current_user)
    try:
        outcome, request = crud.handle_request(str(request_id), company_id, handler_id, reply)
    except Exception:
        logger.exception("Failed to handle HR request %s", request_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    if outcome is not crud.HandleOutcome.DONE:
        status_code, detail = _HANDLE_REFUSED[outcome]
        raise HTTPException(status_code=status_code, detail=detail)
    logger.info("HR request %s %s by %s", request_id, request["status"], handler_id)
    return {"request": request}


@hr_requests_route.post("/hr-requests/{request_id}/reply")
def reply_to_request(request_id: UUID, body: Reply, current_user=Depends(require_hr_admin)):
    return _handle(request_id, current_user, body.reply)


@hr_requests_route.post("/hr-requests/{request_id}/close")
def close_request(request_id: UUID, current_user=Depends(require_hr_admin)):
    """Close without a reply, e.g. when HR handled it in person."""
    return _handle(request_id, current_user, None)
