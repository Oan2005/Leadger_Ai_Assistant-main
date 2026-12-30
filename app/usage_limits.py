"""
Plan limits applied to requests (the limits are defined in app/plans.py).

  * Daily questions: reserve_question() before an answer is looked up or generated; the
    reservation is released if that answer fails. Refused with 429 ``daily_question_limit``.
  * Members: ensure_member_capacity() before sending an invitation (people plus pending
    invitations), ensure_room_to_join() before an invitation is accepted. Refused with 403
    ``member_limit`` / ``workspace_full``.
  * Storage: checked on upload by company_crud.can_add_to_namespace(); refused with 413
    ``storage_limit`` (storage_limit_error()).
  * Features (missing-policy suggestions, exports): ensure_feature(); refused with 403
    ``plan_feature`` on plans that don't include them.

Refusals carry ``detail = {"code", "message", ...}`` so the frontend can show them in the user's
language. These are product limits, not abuse protection: app/rate_limit.py still applies.

PLAN_LIMITS_ENABLED=false turns off the daily question and member limits and the feature checks (the test suites that
don't test them do). If the usage counter can't be read or written, the request is allowed and the
error logged: a database problem shouldn't stop employees getting answers.
"""
import logging
import os
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from fastapi import HTTPException

from app.database.crud import plan_crud
from app.plans import PLANS, Plan, get_plan

logger = logging.getLogger(__name__)

_ENABLED = os.getenv("PLAN_LIMITS_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")


def limits_enabled() -> bool:
    return _ENABLED


def today_utc(now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date()


def next_reset(now: datetime | None = None) -> datetime:
    """When the daily question count starts again: the next midnight UTC."""
    return datetime.combine(today_utc(now) + timedelta(days=1), time.min, tzinfo=timezone.utc)


def company_plan(company_id: str) -> Plan:
    return get_plan(plan_crud.get_company_plan_key(company_id))


# -- daily questions ----------------------------------------------------------------------------

@dataclass
class QuestionReservation:
    """One counted question. release() gives it back (once) when the answer fails."""
    company_id: str | None = None
    day: date | None = None
    _released: bool = field(default=False, repr=False)

    def release(self) -> None:
        if self._released or self.company_id is None:
            return
        self._released = True
        try:
            plan_crud.release_question(self.company_id, self.day)
        except Exception:
            logger.exception("Could not release a question for company %s", self.company_id)


def reserve_question(company_id: str) -> QuestionReservation:
    """Counts a question against the company's daily limit, or raises 429 when it is used up."""
    if not _ENABLED:
        return QuestionReservation()
    day = today_utc()
    try:
        counted = plan_crud.reserve_question(company_id, day)
    except Exception:
        logger.exception("Daily question count unavailable for company %s; allowing the question", company_id)
        return QuestionReservation()
    if counted:
        return QuestionReservation(company_id, day)

    try:
        limit = company_plan(company_id).questions_per_day
    except Exception:
        limit = None
    resets_at = next_reset()
    retry_after = max(1, int((resets_at - datetime.now(timezone.utc)).total_seconds()))
    raise HTTPException(
        status_code=429,
        detail={
            "code": "daily_question_limit",
            "message": f"Your company has used all {limit} questions for today. Questions open again at midnight UTC."
            if limit is not None else "Your company has used all its questions for today.",
            "limit": limit,
            "resets_at": resets_at.isoformat().replace("+00:00", "Z"),
        },
        headers={"Retry-After": str(retry_after)},
    )


# -- members ------------------------------------------------------------------------------------

def ensure_member_capacity(company_id: str, invite_email: str | None = None) -> None:
    """Raises 403 when inviting ``invite_email`` would take the company past its member limit.
    Pending invitations hold a seat, except this address's own (a new invitation replaces it)."""
    if not _ENABLED:
        return
    try:
        plan = company_plan(company_id)
        if plan.members is None:
            return
        members, pending = plan_crud.member_usage(company_id, exclude_email=invite_email)
    except Exception:
        logger.exception("Member count unavailable for company %s; allowing the invitation", company_id)
        return
    if members + pending + 1 > plan.members:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "member_limit",
                "message": f"Your plan allows {plan.members} members, including pending invitations.",
                "limit": plan.members,
            },
        )


def ensure_room_to_join(company_id: str) -> None:
    """Raises 403 when the company already has as many members as its plan allows (accepting an
    invitation after a downgrade, for example)."""
    if not _ENABLED:
        return
    try:
        plan = company_plan(company_id)
        if plan.members is None:
            return
        members, _ = plan_crud.member_usage(company_id)
    except Exception:
        logger.exception("Member count unavailable for company %s; allowing the signup", company_id)
        return
    if members >= plan.members:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "workspace_full",
                "message": "This workspace has reached its member limit. Ask your administrator to make room.",
                "limit": plan.members,
            },
        )


# -- features -----------------------------------------------------------------------------------

_FEATURE_NAMES = {
    "policy_gaps": "Missing-policy suggestions",
    "exports": "CSV and PDF exports",
    "weekly_report": "Weekly HR report emails",
    "review_reminders": "Document review reminders",
    "approved_answers": "Approved answers",
    "department_documents": "Department documents",
    "audit_log": "The audit log",
    "sso": "Google and Microsoft sign-in",
    "slack": "Asking from Slack",
}
# Named in the singular: "... is part of".
_SINGULAR_FEATURES = {"audit_log", "sso", "slack"}


def _plans_with(feature: str) -> str:
    """"the Pro and Max plans" or "the Max plan": the plans that include ``feature``."""
    names = [plan.name for plan in PLANS.values() if plan.has(feature)]
    if len(names) == 1:
        return f"the {names[0]} plan"
    return "the " + ", ".join(names[:-1]) + f" and {names[-1]} plans"


def ensure_feature(company_id: str, feature: str) -> None:
    """Raises 403 ``plan_feature`` when the company's plan doesn't include ``feature``."""
    if not _ENABLED:
        return
    try:
        plan = company_plan(company_id)
    except Exception:
        logger.exception("Plan unavailable for company %s; allowing %s", company_id, feature)
        return
    if plan.has(feature):
        return
    raise HTTPException(
        status_code=403,
        detail={
            "code": "plan_feature",
            "feature": feature,
            "plan": plan.key,
            "message": f"{_FEATURE_NAMES.get(feature, feature)} {'is' if feature in _SINGULAR_FEATURES else 'are'} "
                       f"part of {_plans_with(feature)}.",
        },
    )


# -- storage ------------------------------------------------------------------------------------

def storage_limit_error() -> HTTPException:
    return HTTPException(
        status_code=413,
        detail={
            "code": "storage_limit",
            "message": "This upload would go over your plan's storage limit. Delete documents you no longer need, or upgrade your plan.",
        },
    )
