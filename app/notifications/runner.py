"""Sends the scheduled emails: the weekly HR report and document review reminders (Pro and Max).

A background thread started with the app calls run_due() every few minutes. Each email is claimed
in scheduled_emails before it's sent, so several app instances, restarts or a manual run of
``python scripts/send_scheduled_emails.py`` never send one twice. A failed send is retried on later
passes, up to notifications_crud.MAX_ATTEMPTS times.

The app has to be running for these to go out: on a host that stops idle apps, keep one instance
always on, or run the script from a cron job instead.
"""
import logging
import os
import threading
from datetime import datetime, timezone

from app.database.crud import notifications_crud as crud
from app.database.crud.notifications_crud import REVIEW_REMINDER, WEEKLY_REPORT
from app.features.invitation.routes import APP_BASE_URL, SMTP_FROM, _smtp_config_problem, deliver_email
from app.notifications import emails, schedule
from app.notifications.report import build_weekly_report
from app.plans import PLANS, REVIEW_REMINDERS, WEEKLY_REPORT as WEEKLY_REPORT_FEATURE, get_plan

logger = logging.getLogger(__name__)

ENABLED = os.getenv("SCHEDULED_EMAILS_ENABLED", "true").lower() != "false"
INTERVAL_SECONDS = max(60, int(os.getenv("SCHEDULED_EMAILS_INTERVAL_SECONDS", "600")))
# The first pass waits a little after startup, for the database pool and the app to settle.
STARTUP_DELAY_SECONDS = 60
_warned_unconfigured = False


def _send(people: list[dict], render, purpose: str) -> tuple[int, list[str]]:
    """Renders and sends one email per person. (sent, user-safe errors)."""
    sent, errors = 0, []
    for person in people:
        email = render(person)
        problem = deliver_email(emails.build_message(person["email"], email, SMTP_FROM), person["email"], purpose)
        if problem:
            errors.append(f"{person['email']}: {problem}")
        else:
            sent += 1
    return sent, errors


def send_weekly_report(company: dict, send_day, tz) -> str:
    """Builds and sends the company's report for ``send_day`` to everyone who gets it, and returns
    the status to record: "sent", "skipped" (nothing to report, or nobody to send it to) or "failed"."""
    report = build_weekly_report(company, send_day, tz)
    people = [p for p in crud.recipients(company["company_id"], WEEKLY_REPORT) if report.has_news_for(p["role"])]
    if not people:
        crud.finish(company["company_id"], WEEKLY_REPORT, send_day, "skipped")
        return "skipped"
    sent, errors = _send(people, lambda p: emails.render_weekly_report(report, p, APP_BASE_URL), "Weekly report")
    status = "sent" if sent else "failed"
    crud.finish(company["company_id"], WEEKLY_REPORT, send_day, status, sent, "; ".join(errors))
    return status


def _weekly_report_if_due(company: dict, tz, now: datetime) -> str | None:
    send_day = schedule.weekly_report_due(now, tz, company["report_day"])
    if send_day is None or not crud.claim(company["company_id"], WEEKLY_REPORT, send_day):
        return None
    try:
        return send_weekly_report(company, send_day, tz)
    except Exception as exc:
        crud.finish(company["company_id"], WEEKLY_REPORT, send_day, "failed", error=f"{type(exc).__name__}: {exc}")
        raise


def _review_reminders_if_due(company: dict, tz, now: datetime) -> str | None:
    today = schedule.reminder_day(now, tz)
    documents = crud.documents_for_review(company["company_id"], today)
    notices = [(d, stage) for d in documents
               if (stage := crud.notice_stage(d["review_by"], d["review_notice"], today))]
    if not notices or not crud.claim(company["company_id"], REVIEW_REMINDER, today):
        return None
    try:
        people = crud.recipients(company["company_id"], REVIEW_REMINDER)
        if not people:
            # Nobody wants them: count these as sent, so turning reminders back on later doesn't
            # bring a batch of old ones.
            crud.record_notices(company["company_id"], notices)
            crud.finish(company["company_id"], REVIEW_REMINDER, today, "skipped")
            return "skipped"
        sent, errors = _send(
            people,
            lambda p: emails.render_review_reminder(company["company_name"], notices, p, APP_BASE_URL, crud.DUE_SOON_DAYS),
            "Review reminder",
        )
        if sent:
            crud.record_notices(company["company_id"], notices)
        status = "sent" if sent else "failed"
        crud.finish(company["company_id"], REVIEW_REMINDER, today, status, sent, "; ".join(errors))
        return status
    except Exception as exc:
        crud.finish(company["company_id"], REVIEW_REMINDER, today, "failed", error=f"{type(exc).__name__}: {exc}")
        raise


def run_due(now: datetime | None = None) -> dict[str, dict[str, str]]:
    """One pass: sends whatever is due for every company on a plan with these emails.
    Returns {company_id: {kind: status}} for what it attempted."""
    now = now or datetime.now(timezone.utc)
    problem = _smtp_config_problem()
    if problem:
        global _warned_unconfigured
        if not _warned_unconfigured:  # once, not every pass
            logger.warning("Scheduled emails not sent: %s", problem)
            _warned_unconfigured = True
        return {}
    plan_keys = [key for key, plan in PLANS.items() if plan.has(WEEKLY_REPORT_FEATURE) or plan.has(REVIEW_REMINDERS)]
    results: dict[str, dict[str, str]] = {}
    for company in crud.companies_on_plans(plan_keys):
        plan, tz = get_plan(company["plan"]), schedule.zone(company["timezone"])
        for feature, job in ((WEEKLY_REPORT_FEATURE, _weekly_report_if_due), (REVIEW_REMINDERS, _review_reminders_if_due)):
            if not plan.has(feature):
                continue
            try:
                status = job(company, tz, now)
            except Exception:
                logger.exception("Scheduled %s failed for company %s", feature, company["company_id"])
                status = "failed"
            if status:
                results.setdefault(company["company_id"], {})[feature] = status
                logger.info("Scheduled %s for company %s: %s", feature, company["company_id"], status)
    return results


# -- background thread ----------------------------------------------------------------------------

_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop() -> None:
    if _stop.wait(STARTUP_DELAY_SECONDS):
        return
    while True:
        try:
            run_due()
        except Exception:  # noqa: BLE001 -- the next pass tries again
            logger.exception("Scheduled email pass failed")
        if _stop.wait(INTERVAL_SECONDS):
            return


def start() -> None:
    """Starts the background thread (once). SCHEDULED_EMAILS_ENABLED=false turns it off."""
    global _thread
    if not ENABLED:
        logger.info("Scheduled emails are turned off (SCHEDULED_EMAILS_ENABLED=false)")
        return
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="scheduled-emails", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
    if _thread:
        _thread.join(timeout=10)
