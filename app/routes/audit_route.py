"""The audit log page (Max plan, admins): who did what in the workspace, newest first, and its CSV
download. What gets recorded is decided in app/audit.py."""
import json
import logging
from datetime import timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from app import audit
from app.auth.user_auth import caller_profile, require_admin
from app.database.crud import audit_crud
from app.database.crud.users_crud import get_user_by_id
from app.exports import csv_response
from app.plans import AUDIT_LOG
from app.routes.policy_gaps_route import since_days
from app.usage_limits import ensure_feature

logger = logging.getLogger(__name__)
audit_route = APIRouter(tags=["audit log"])

_UNAVAILABLE = "The audit log is unavailable right now. Please try again."
PAGE_SIZE = 50
# A download holds at most this many entries (the newest), in pages of _EXPORT_PAGE.
MAX_EXPORT_ROWS = 50_000
_EXPORT_PAGE = 1_000

Area = Literal["auth", "member", "document", "department", "approved_answer", "company", "export"]
assert set(Area.__args__) == set(audit.AREAS)  # noqa: S101 (keeps the filter and app/audit.py in step)

_DAYS = Query(None, ge=1, le=3650, description="Only the last N days; omit for all time.")

EXPORT_HEADER = ["When (UTC)", "Person", "Email", "Role", "What happened", "Action", "About", "Details", "IP address"]


def _admin(current_user) -> dict:
    profile = caller_profile(current_user, get_user_by_id)
    if not profile:
        raise HTTPException(status_code=404, detail="User not found.")
    ensure_feature(profile["company_id"], AUDIT_LOG)
    return profile


def _iso(value) -> str | None:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if value else None


def _entry(row: dict) -> dict:
    actor = None
    if row["actor_user_id"] or row["actor_name"] or row["actor_email"]:
        actor = {"user_id": row["actor_user_id"], "name": row["actor_name"], "email": row["actor_email"],
                 "role": row["actor_role"]}
    target = None
    if row["target_type"] or row["target_label"]:
        target = {"type": row["target_type"], "id": row["target_id"], "label": row["target_label"]}
    return {
        "id": row["audit_id"],
        "at": _iso(row["created_at"]),
        "action": row["action"],
        "area": row["action"].split(".", 1)[0],
        "actor": actor,
        "target": target,
        "details": row["details"] or {},
        "ip": row["ip_address"],
    }


@audit_route.get("/audit-log")
def list_audit_log(
    area: Area | None = Query(None, description="Only entries of this area, e.g. member or document."),
    actor: UUID | None = Query(None, description="Only what this person did."),
    days: int | None = _DAYS,
    before: UUID | None = Query(None, description="The id of the last entry of the previous page."),
    current_user=Depends(require_admin),
):
    company_id = str(_admin(current_user)["company_id"])
    try:
        cursor = None
        if before:
            at = audit_crud.entry_time(company_id, str(before))
            if at is None:
                raise HTTPException(status_code=404, detail="Entry not found.")
            cursor = (at, str(before))
        rows = audit_crud.list_entries(company_id, prefix=area, actor_id=str(actor) if actor else None,
                                       since=since_days(days), before=cursor, limit=PAGE_SIZE + 1)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Could not read the audit log of company %s", company_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    entries = [_entry(r) for r in rows[:PAGE_SIZE]]
    more = len(rows) > PAGE_SIZE
    return {"entries": entries, "next_before": entries[-1]["id"] if more and entries else None}


@audit_route.get("/audit-log/actors")
def list_audit_actors(current_user=Depends(require_admin)):
    """Everyone who did something recorded in the log, for the "Person" filter."""
    company_id = str(_admin(current_user)["company_id"])
    try:
        return {"actors": audit_crud.actors(company_id)}
    except Exception:
        logger.exception("Could not read the audit log actors of company %s", company_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)


def _details_text(details: dict) -> str:
    return json.dumps(details, ensure_ascii=False, sort_keys=True, default=str) if details else ""


@audit_route.get("/exports/audit-log.csv")
def export_audit_log(
    area: Area | None = Query(None),
    actor: UUID | None = Query(None),
    days: int | None = _DAYS,
    current_user=Depends(require_admin),
):
    admin = _admin(current_user)
    company_id = str(admin["company_id"])
    rows, cursor = [], None
    try:
        while len(rows) < MAX_EXPORT_ROWS:
            page = audit_crud.list_entries(company_id, prefix=area, actor_id=str(actor) if actor else None,
                                           since=since_days(days), before=cursor, limit=_EXPORT_PAGE)
            rows.extend(page)
            if len(page) < _EXPORT_PAGE:
                break
            cursor = (page[-1]["created_at"], page[-1]["audit_id"])
    except Exception:
        logger.exception("Could not export the audit log of company %s", company_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    lines = [
        (r["created_at"], r["actor_name"], r["actor_email"], r["actor_role"], audit.ACTIONS.get(r["action"], r["action"]),
         r["action"], r["target_label"], _details_text(r["details"]), r["ip_address"])
        for r in rows[:MAX_EXPORT_ROWS]
    ]
    response = csv_response("audit-log", EXPORT_HEADER, lines)
    audit.record(admin, "export.downloaded", details={"export": "audit_log", "area": area, "days": days})
    return response
