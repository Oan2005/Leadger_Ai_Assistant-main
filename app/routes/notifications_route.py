"""Email settings for the weekly HR report and document review reminders (Pro and Max plans):
each person's choices and language, the company's report schedule, and a preview of the report."""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app import audit
from app.auth.user_auth import caller_profile, require_admin, require_hr_admin
from app.database.crud import notifications_crud
from app.database.crud.users_crud import get_user_by_id
from app.features.invitation.routes import APP_BASE_URL, SMTP_FROM, deliver_email
from app.notifications import emails, schedule
from app.notifications.report import build_weekly_report
from app.plans import REVIEW_REMINDERS, WEEKLY_REPORT
from app.rate_limit import limit_test_email
from app.usage_limits import company_plan, ensure_feature

notifications_route = APIRouter(tags=["notifications"])

Language = Literal["en", "ar"]


def _profile(current_user) -> dict:
    profile = caller_profile(current_user, get_user_by_id)
    if not profile:
        raise HTTPException(status_code=404, detail="User not found")
    return profile


# -- each person's settings -----------------------------------------------------------------------

class NotificationSettingsUpdate(BaseModel):
    language: Language | None = None
    weekly_report: bool | None = None
    review_reminders: bool | None = None


def _settings_response(profile: dict, settings: dict) -> dict:
    """The settings, plus which emails this person can get at all: the plan must include them, and
    review reminders only go to admins (they manage documents)."""
    plan = company_plan(profile["company_id"])
    return {
        **settings,
        "available": {
            "weekly_report": plan.has(WEEKLY_REPORT),
            "review_reminders": plan.has(REVIEW_REMINDERS) and profile.get("role") == "admin",
        },
    }


@notifications_route.get("/me/notifications")
def get_notification_settings(current_user=Depends(require_hr_admin)):
    profile = _profile(current_user)
    return _settings_response(profile, notifications_crud.get_user_settings(profile["user_id"]))


@notifications_route.put("/me/notifications")
def update_notification_settings(body: NotificationSettingsUpdate, current_user=Depends(require_hr_admin)):
    """Changes only the settings given. The app sends ``language`` whenever the person switches
    language, so emails come in the language they use Leadger in."""
    profile = _profile(current_user)
    settings = notifications_crud.save_user_settings(profile["user_id"], body.model_dump(exclude_none=True))
    return _settings_response(profile, settings)


# -- the company's report schedule ----------------------------------------------------------------

class ReportSchedule(BaseModel):
    report_day: int = Field(..., ge=1, le=7, description="ISO weekday: 1 = Monday ... 7 = Sunday")
    timezone: str | None = Field(None, max_length=64, description="IANA time zone, e.g. Asia/Riyadh; null for UTC")


def _schedule_response(company: dict) -> dict:
    tz = schedule.zone(company["timezone"])
    next_send = schedule.next_weekly_send(datetime.now(timezone.utc), tz, company["report_day"])
    return {
        "report_day": company["report_day"],
        "timezone": company["timezone"],
        "send_hour": schedule.SEND_HOUR,
        "next_send_at": next_send.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


@notifications_route.get("/company/report-schedule")
def get_report_schedule(current_user=Depends(require_admin)):
    profile = _profile(current_user)
    ensure_feature(profile["company_id"], WEEKLY_REPORT)
    company = notifications_crud.get_company(profile["company_id"])
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    return _schedule_response(company)


@notifications_route.put("/company/report-schedule")
def update_report_schedule(body: ReportSchedule, current_user=Depends(require_admin)):
    profile = _profile(current_user)
    ensure_feature(profile["company_id"], WEEKLY_REPORT)
    timezone_name = (body.timezone or "").strip() or None
    if timezone_name and not schedule.is_known_timezone(timezone_name):
        raise HTTPException(status_code=422, detail="Unknown time zone.")
    before = audit.lookup(notifications_crud.get_company, profile["company_id"])
    company = notifications_crud.save_report_schedule(profile["company_id"], body.report_day, timezone_name)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    if before and (before["report_day"], before["timezone"]) != (company["report_day"], company["timezone"]):
        audit.record(profile, "company.report_schedule_changed", target_type="company",
                     target_id=company["company_id"], target_label=company["company_name"],
                     details={"report_day": company["report_day"], "timezone": company["timezone"],
                              "was": {"report_day": before["report_day"], "timezone": before["timezone"]}})
    return _schedule_response(company)


# -- preview and test -----------------------------------------------------------------------------

def _render_for(profile: dict, lang: str | None) -> tuple[emails.Email, dict]:
    """The report as it would go out today (covering the past seven days) to this person."""
    company = notifications_crud.get_company(profile["company_id"])
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    tz = schedule.zone(company["timezone"])
    today = schedule.local_today(datetime.now(timezone.utc), tz)
    report = build_weekly_report(company, today, tz)
    language = lang or notifications_crud.get_user_settings(profile["user_id"])["language"]
    person = {"role": profile.get("role"), "language": language, "email": profile.get("email")}
    period = {"first_day": report.first_day.isoformat(), "last_day": report.last_day.isoformat()}
    return emails.render_weekly_report(report, person, APP_BASE_URL), period


@notifications_route.get("/notifications/weekly-report/preview")
def preview_weekly_report(lang: Language | None = Query(None), current_user=Depends(require_hr_admin)):
    profile = _profile(current_user)
    ensure_feature(profile["company_id"], WEEKLY_REPORT)
    email, period = _render_for(profile, lang)
    return {"subject": email.subject, "html": email.html, **period}


class TestEmail(BaseModel):
    lang: Language | None = None


@notifications_route.post("/notifications/weekly-report/test", dependencies=[Depends(limit_test_email)])
def send_test_weekly_report(body: TestEmail = Body(default_factory=TestEmail), current_user=Depends(require_hr_admin)):
    """Emails this week's report to the caller now, to check it arrives and how it looks."""
    profile = _profile(current_user)
    ensure_feature(profile["company_id"], WEEKLY_REPORT)
    email, _ = _render_for(profile, body.lang)
    recipient = profile.get("email")
    if not recipient:
        raise HTTPException(status_code=422, detail="Your account has no email address.")
    problem = deliver_email(emails.build_message(recipient, email, SMTP_FROM), recipient, "Test weekly report")
    if problem:
        raise HTTPException(status_code=502, detail=problem)
    return {"sent_to": recipient}
