"""
Audit log
=========

Who did what in a workspace: sign-ins, invitations and changes to people, documents, departments,
approved answers and company settings, and every CSV download. Admins read it on the Max plan
(app/routes/audit_route.py). It is recorded on every plan, so a company that upgrades already has
its history.

``record()`` is called by a route once its change has succeeded. Writing is best effort: when the
database can't take the entry the failure is logged and the action still succeeds, because a
missing log line is better than an admin who can't remove a member.

Each entry keeps the actor's name, email and role as they were, so it still reads correctly after
the person changes role or leaves. The client's IP address and browser come from the request
(RequestContextMiddleware, added in main.py). Entries older than AUDIT_RETENTION_DAYS (365 by
default; 0 keeps them forever) are removed now and then. AUDIT_LOG_ENABLED=false turns recording
off (the test suites that don't test it do).
"""
import contextvars
import ipaddress
import logging
import os
import threading
import time

from app.database.crud import audit_crud

logger = logging.getLogger(__name__)

# What can be recorded, by area. The area is the part before the dot; the audit log page filters on it.
ACTIONS = {
    # Sign-ins. details.method: "password", "google" or "microsoft".
    "auth.signed_in": "Signed in",
    "auth.sign_in_failed": "Sign-in refused",
    "auth.password_reset": "Reset their password",
    # People and invitations.
    "member.invited": "Invited someone",
    "member.invitation_revoked": "Revoked an invitation",
    "member.joined": "Joined the workspace",
    "member.updated": "Changed someone's details",
    "member.role_changed": "Changed someone's role",
    "member.departments_changed": "Changed someone's departments",
    "member.removed": "Removed someone",
    # Documents.
    "document.uploaded": "Uploaded a document",
    "document.archived": "Archived a document",
    "document.restored": "Restored a document",
    "document.deleted": "Deleted a document",
    "document.access_changed": "Changed who can see a document",
    "document.review_date_set": "Set a document's review date",
    "document.reviewed": "Marked a document as reviewed",
    # Departments.
    "department.created": "Created a department",
    "department.renamed": "Renamed a department",
    "department.deleted": "Deleted a department",
    # Approved answers.
    "approved_answer.created": "Added an approved answer",
    "approved_answer.updated": "Changed an approved answer",
    "approved_answer.deleted": "Deleted an approved answer",
    # Company settings.
    "company.renamed": "Renamed the workspace",
    "company.report_schedule_changed": "Changed the weekly report schedule",
    "company.sso_changed": "Changed the sign-in settings",
    "company.slack_connected": "Connected Slack",
    # details.by is "slack" when it was removed in Slack itself; then there is no actor.
    "company.slack_disconnected": "Disconnected Slack",
    # Downloads. details.export names which one.
    "export.downloaded": "Downloaded a CSV file",
}
AREAS = ("auth", "member", "document", "department", "approved_answer", "company", "export")

_USER_AGENT_CHARS = 300
_PURGE_EVERY_SECONDS = 6 * 3600

_request = contextvars.ContextVar("audit_request", default=(None, None))


def enabled() -> bool:
    return os.getenv("AUDIT_LOG_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")


def retention_days() -> int:
    try:
        return max(0, int(os.getenv("AUDIT_RETENTION_DAYS", "365")))
    except ValueError:
        return 365


class RequestContextMiddleware:
    """Keeps the client's IP address and browser for this request, for ``record()``. Plain ASGI, so
    the values reach sync routes, which run in worker threads with a copy of this context. The IP is
    the proxy's X-Forwarded-For once uvicorn trusts it (see app/rate_limit.py)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        user_agent = None
        for name, value in scope.get("headers") or ():
            if name == b"user-agent":
                user_agent = value.decode("latin-1")[:_USER_AGENT_CHARS]
                break
        token = _request.set((client[0] if client else None, user_agent))
        try:
            await self.app(scope, receive, send)
        finally:
            _request.reset(token)


def _ip(value) -> str | None:
    try:
        return str(ipaddress.ip_address(str(value)))
    except ValueError:
        return None  # "testclient", "unknown"


def _actor_fields(actor) -> dict:
    """The actor's id, name, email and role from a users-row dict (caller_profile)."""
    actor = actor or {}
    user_id = actor.get("user_id")
    return {
        "actor_user_id": str(user_id) if user_id else None,
        "actor_name": actor.get("full_name"),
        "actor_email": actor.get("email"),
        "actor_role": actor.get("role"),
    }


def record(actor: dict | None, action: str, *, company_id: str | None = None, target_type: str | None = None,
           target_id=None, target_label: str | None = None, details: dict | None = None) -> None:
    """Adds an entry to the company's log, after the action it describes has succeeded. ``actor`` is
    the caller's users row (caller_profile); ``company_id`` defaults to theirs. Never raises."""
    if not enabled():
        return
    if action not in ACTIONS:
        logger.error("Unknown audit action %r; not recorded", action)
        return
    company_id = company_id or (actor or {}).get("company_id")
    if not company_id:
        return
    ip, user_agent = _request.get()
    entry = {
        "company_id": str(company_id),
        **_actor_fields(actor),
        "action": action,
        "target_type": target_type,
        "target_id": str(target_id) if target_id is not None else None,
        "target_label": (target_label or None) and str(target_label)[:300],
        "details": {k: v for k, v in (details or {}).items() if v is not None},
        "ip_address": _ip(ip) if ip else None,
        "user_agent": user_agent,
    }
    try:
        audit_crud.insert(entry)
    except Exception:
        logger.exception("Could not record %s in the audit log of company %s", action, company_id)
        return
    _purge_now_and_then()


_purge_lock = threading.Lock()
_last_purge: float | None = None


def _purge_now_and_then(clock=time.monotonic) -> None:
    """Removes entries past the retention period, at most every few hours per process."""
    global _last_purge
    days = retention_days()
    if not days:
        return
    with _purge_lock:
        now = clock()
        if _last_purge is not None and now - _last_purge < _PURGE_EVERY_SECONDS:
            return
        _last_purge = now
    try:
        removed = audit_crud.purge_older_than(days)
        if removed:
            logger.info("Removed %d audit log entries older than %d days", removed, days)
    except Exception:
        logger.exception("Could not remove old audit log entries")


def lookup(fn, *args, default=None, **kwargs):
    """``fn(*args, **kwargs)`` for an entry, or ``default`` when it fails: a read that is only there
    for the log must never fail the action it records."""
    try:
        return fn(*args, **kwargs)
    except Exception:
        logger.warning("Could not read %s for the audit log", getattr(fn, "__name__", "data"), exc_info=True)
        return default


def member_label(member: dict | None) -> str | None:
    """"Name <email>" for a person in an entry's target."""
    if not member:
        return None
    name, email = (member.get("full_name") or "").strip(), (member.get("email") or "").strip()
    if name and email:
        return f"{name} <{email}>"
    return name or email or None


def department_names(company_id: str, department_ids) -> list[str]:
    """The names of the company's departments with these ids (for an entry's details). Best effort:
    the ids themselves when the names can't be read."""
    ids = [str(d) for d in department_ids or []]
    if not ids:
        return []
    try:
        from app.database.crud import departments_crud  # noqa: PLC0415 (avoids an import cycle)
        names = {d["department_id"]: d["name"] for d in departments_crud.list_departments(company_id)}
    except Exception:
        logger.warning("Could not read department names for the audit log", exc_info=True)
        return ids
    return sorted((names.get(i, i) for i in ids), key=str.lower)
