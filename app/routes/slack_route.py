"""Slack (Max plan): connecting a company's workspace, and the messages Slack sends. app/chat_apps/slack.py
explains how it works."""
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app import audit
from app.auth.user_auth import caller_profile, require_admin
from app.chat_apps import slack
from app.database.crud import slack_crud
from app.database.crud.users_crud import get_user_by_id
from app.plans import SLACK
from app.usage_limits import company_plan, ensure_feature, limits_enabled

logger = logging.getLogger(__name__)
slack_route = APIRouter(tags=["slack"])

_NOT_SET_UP = "Slack isn't set up on this server yet."
_MAX_EVENT_BYTES = 1_000_000


class CompleteRequest(BaseModel):
    code: str = Field(min_length=1, max_length=500)
    state: str = Field(min_length=1, max_length=2000)


def _admin(current_user) -> dict:
    profile = caller_profile(current_user, get_user_by_id)
    if not profile:
        raise HTTPException(status_code=404, detail="User not found.")
    return profile


def _status(company_id: str, connection: dict | None) -> dict:
    """What the Company page shows. Never includes the token."""
    return {
        "available": slack.configured(),
        "plan_allows": not limits_enabled() or company_plan(company_id).has(SLACK),
        "connection": {"team_name": connection["team_name"], "connected_at": connection["connected_at"]}
        if connection else None,
    }


@slack_route.get("/company/slack")
def get_slack(current_user=Depends(require_admin)):
    """Readable on every plan, so a company that left Max can still see and remove its connection."""
    company_id = _admin(current_user)["company_id"]
    return _status(company_id, slack_crud.for_company(company_id))


@slack_route.post("/company/slack/connect")
def start_connecting(current_user=Depends(require_admin)):
    """Slack's approval page; the browser goes there next."""
    admin = _admin(current_user)
    ensure_feature(admin["company_id"], SLACK)
    if not slack.configured():
        raise HTTPException(status_code=409, detail=_NOT_SET_UP)
    return {"url": slack.connect_url(admin["company_id"], admin["user_id"])}


@slack_route.post("/company/slack/complete")
def complete_connecting(body: CompleteRequest, current_user=Depends(require_admin)):
    admin = _admin(current_user)
    company_id = admin["company_id"]
    ensure_feature(company_id, SLACK)
    if not slack.configured():
        raise HTTPException(status_code=409, detail=_NOT_SET_UP)
    try:
        connection = slack.connect(company_id, admin["user_id"], body.code, body.state)
    except slack.ConnectRefused as e:
        raise HTTPException(status_code=400, detail=str(e))
    audit.record(admin, "company.slack_connected", target_type="company", target_id=company_id,
                 target_label=connection["team_name"])
    return _status(company_id, connection)


@slack_route.delete("/company/slack")
def disconnect(current_user=Depends(require_admin)):
    """Works on every plan."""
    admin = _admin(current_user)
    company_id = admin["company_id"]
    connection = slack_crud.remove(company_id)
    if connection:
        if slack.configured():
            slack.uninstall(connection)
        audit.record(admin, "company.slack_disconnected", target_type="company", target_id=company_id,
                     target_label=connection["team_name"])
    return _status(company_id, None)


@slack_route.post("/slack/events", include_in_schema=False)
async def slack_events(request: Request):
    """Public: Slack posts here. Nothing is read from the body before its signature checks out."""
    if not slack.configured():
        raise HTTPException(status_code=404, detail="Not Found")
    body = b""
    async for part in request.stream():
        body += part
        if len(body) > _MAX_EVENT_BYTES:
            raise HTTPException(status_code=413, detail="Too large")
    if not slack.verify_signature(request.headers.get("x-slack-request-timestamp"),
                                  request.headers.get("x-slack-signature"), body):
        raise HTTPException(status_code=401, detail="Invalid signature")
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid request")
    if payload.get("type") == "url_verification":  # Slack checking this address when the app is set up
        return {"challenge": payload.get("challenge")}
    slack.receive(payload)
    return Response(status_code=200)
