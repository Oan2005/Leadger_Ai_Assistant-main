"""
Slack (Max plan)
================

Employees ask the assistant in a private message to the Leadger app in their company's Slack.

Connecting (an admin, on the Company page; app/routes/slack_route.py):
  1. ``connect_url()`` gives Slack's approval page, with a ``state`` only this server can make: it
     names the admin and company and stops working after ten minutes.
  2. Slack sends the admin back to APP_BASE_URL/settings/slack?code=…&state=…, and that page sends
     both to ``POST /company/slack/complete`` as the signed-in admin. ``connect()`` checks that the
     state was made for them, so nobody can link a Slack workspace to someone else's company.
  3. The bot token Slack returns is stored encrypted with SLACK_TOKEN_KEY.

Messages: Slack posts events to ``/slack/events``. ``verify_signature()`` checks that Slack sent them,
``receive()`` returns at once (Slack wants a reply within three seconds and otherwise sends the event
again) and a worker thread answers. Only private messages are answered, because an answer may come
from a document that others in a channel aren't allowed to see; a mention in a channel gets a note
that only that person sees.

The person is found by the confirmed email of their Slack profile, among the members of the company
that connected this Slack workspace (app/chat_apps/asking.py). People from other workspaces, bots
and unconfirmed emails get no answer.

Setup: docs/SLACK_SETUP.md. Without all four SLACK_* settings the feature is off.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken

from app import audit
from app.RAG.language import reply_language
from app.RAG.small_talk import small_talk_reply
from app.chat_apps import asking
from app.database.crud import slack_crud
from app.features.invitation.routes import APP_BASE_URL
from app.plans import SLACK
from app.rate_limit import MINUTE, SlidingWindow

logger = logging.getLogger(__name__)

CALLBACK_PATH = "/settings/slack"
SCOPES = ("app_mentions:read", "chat:write", "im:history", "users:read", "users:read.email")

_API = "https://slack.com/api/"
_STATE_SECONDS = 600
_SIGNATURE_SECONDS = 300
_MAX_ANSWER_CHARS = 11_000  # Slack takes 12,000 in one message's markdown
_MAX_NOTIFICATION_CHARS = 300


class SlackError(Exception):
    """Slack refused a request, or couldn't be reached. ``str(e)`` is Slack's error code."""


class ConnectRefused(Exception):
    """The connection can't be made; ``str(e)`` says why, for the admin."""


# -- settings -----------------------------------------------------------------------------------

def _setting(name: str) -> str:
    return os.getenv(name, "").strip()


def _cipher() -> Fernet | None:
    try:
        return Fernet(_setting("SLACK_TOKEN_KEY"))
    except ValueError:
        return None


def configured() -> bool:
    """Whether this server can use Slack."""
    if not all(_setting(n) for n in ("SLACK_CLIENT_ID", "SLACK_CLIENT_SECRET", "SLACK_SIGNING_SECRET")):
        return False
    if _cipher() is None:
        logger.warning("SLACK_TOKEN_KEY is missing or isn't a valid key, so Slack is off (docs/SLACK_SETUP.md)")
        return False
    return True


def redirect_uri() -> str:
    return f"{APP_BASE_URL}{CALLBACK_PATH}"


# -- Slack's Web API ----------------------------------------------------------------------------

_http = httpx.Client(timeout=10.0)


def _call(method: str, token: str | None = None, *, form: dict | None = None, body: dict | None = None,
          auth: tuple[str, str] | None = None) -> dict:
    """One Web API call. Waits and tries once more when Slack asks for a short pause."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    for attempt in range(2):
        try:
            if body is not None:
                response = _http.post(_API + method, headers=headers, json=body)
            elif auth is not None:
                response = _http.post(_API + method, headers=headers, data=form or {}, auth=auth)
            else:
                response = _http.post(_API + method, headers=headers, data=form or {})
            if response.status_code == 429 and attempt == 0:
                wait = float(response.headers.get("Retry-After", "1"))
                if wait <= 10:
                    time.sleep(wait)
                    continue
            data = response.json()
        except (httpx.HTTPError, ValueError) as e:
            # Not the exception's text: it can hold the address and what was sent.
            raise SlackError(type(e).__name__) from None
        if not isinstance(data, dict) or not data.get("ok"):
            raise SlackError(str(data.get("error") if isinstance(data, dict) else "") or f"http_{response.status_code}")
        return data
    raise SlackError("ratelimited")


# -- connecting ---------------------------------------------------------------------------------

def connect_url(company_id: str, user_id: str) -> str:
    state = _cipher().encrypt(json.dumps({"c": str(company_id), "u": str(user_id)}).encode()).decode()
    return "https://slack.com/oauth/v2/authorize?" + urlencode({
        "client_id": _setting("SLACK_CLIENT_ID"), "scope": ",".join(SCOPES),
        "redirect_uri": redirect_uri(), "state": state,
    })


def _state_is_for(state: str, company_id: str, user_id: str) -> bool:
    try:
        made_for = json.loads(_cipher().decrypt(state.encode(), ttl=_STATE_SECONDS))
    except (InvalidToken, ValueError):
        return False
    return made_for == {"c": str(company_id), "u": str(user_id)}


def uninstall(connection: dict) -> None:
    """Removes the app from a Slack workspace, so its token stops working. Best effort."""
    try:
        _call("apps.uninstall", _token(connection), form={
            "client_id": _setting("SLACK_CLIENT_ID"), "client_secret": _setting("SLACK_CLIENT_SECRET")})
    except Exception as e:
        logger.warning("Could not remove the app from Slack workspace %s: %s", connection["team_id"], e)


def connect(company_id: str, user_id: str, code: str, state: str) -> dict:
    """Finishes connecting: exchanges Slack's code for the bot token and stores it."""
    if not _state_is_for(state, company_id, user_id):
        raise ConnectRefused("This Slack connection was started by someone else or has expired. Please try again.")
    try:
        granted = _call("oauth.v2.access", form={"code": code, "redirect_uri": redirect_uri()},
                        auth=(_setting("SLACK_CLIENT_ID"), _setting("SLACK_CLIENT_SECRET")))
    except SlackError as e:
        logger.warning("Slack refused a connection for company %s: %s", company_id, e)
        raise ConnectRefused("Slack didn't complete the connection. Please try again.") from None

    team, token, bot = granted.get("team") or {}, granted.get("access_token"), granted.get("bot_user_id")
    if granted.get("is_enterprise_install") or not team.get("id"):
        raise ConnectRefused("Connect one Slack workspace, not a whole Slack organization.")
    if not token or not bot or granted.get("token_type") != "bot":
        raise ConnectRefused("Slack didn't complete the connection. Please try again.")
    if granted.get("refresh_token"):
        logger.error("Token rotation is on for the Slack app: its tokens expire after 12 hours. Turn it off.")
        raise ConnectRefused("The Slack app isn't set up correctly on this server. Ask whoever runs it to check it.")

    before = slack_crud.for_company(company_id)
    try:
        saved = slack_crud.save(company_id, team["id"], (team.get("name") or team["id"])[:200], bot,
                                _cipher().encrypt(token.encode()).decode(), user_id)
    except slack_crud.TeamTaken:
        raise ConnectRefused("This Slack workspace is already connected to another Leadger workspace.") from None
    if before and before["team_id"] != saved["team_id"]:
        uninstall(before)
    return saved


def _token(connection: dict) -> str:
    try:
        return _cipher().decrypt(connection["bot_token"].encode()).decode()
    except InvalidToken:
        raise SlackError("SLACK_TOKEN_KEY can't read the stored token; the company must connect Slack again") from None


# -- events from Slack --------------------------------------------------------------------------

def verify_signature(timestamp: str | None, signature: str | None, body: bytes, now: float | None = None) -> bool:
    """Whether Slack sent this body, less than five minutes ago (an older one could be a replay)."""
    secret = _setting("SLACK_SIGNING_SECRET")
    if not secret or not signature or not re.fullmatch(r"[0-9]{1,12}", timestamp or ""):
        return False
    if abs((time.time() if now is None else now) - int(timestamp)) > _SIGNATURE_SECONDS:
        return False
    expected = "v0=" + hmac.new(secret.encode(), b"v0:" + timestamp.encode() + b":" + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())


class SeenEvents:
    """Slack sends an event again when it isn't sure we got it (for about six minutes). In memory, like
    the rate limits: this app runs as one process."""

    def __init__(self, seconds: float = 900, clock=time.monotonic):
        self._seconds, self._clock = seconds, clock
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def first_time(self, event_id: str) -> bool:
        now = self._clock()
        with self._lock:
            while self._seen:  # oldest first
                oldest = next(iter(self._seen))
                if now - self._seen[oldest] < self._seconds:
                    break
                del self._seen[oldest]
            if event_id in self._seen:
                return False
            self._seen[event_id] = now
            return True


_seen = SeenEvents()
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="slack")
_waiting = threading.BoundedSemaphore(100)
# Before anyone is looked up, so a flood from one Slack account costs nothing. Members also have the
# chat limits (app/rate_limit.py).
_PER_SLACK_USER = SlidingWindow(20, MINUTE)


def _wanted(event: dict) -> bool:
    kind = event.get("type")
    if kind in ("app_uninstalled", "tokens_revoked"):
        return True
    # Bots (this app's own answers included), edits, deletions and joins aren't questions.
    if event.get("bot_id") or not event.get("user") or event.get("subtype") not in (None, "file_share"):
        return False
    return kind == "app_mention" or (kind == "message" and event.get("channel_type") == "im")


def receive(payload: dict) -> None:
    """Takes one verified event and returns at once; a worker handles it."""
    event, team_id, event_id = payload.get("event"), payload.get("team_id"), payload.get("event_id")
    if payload.get("type") != "event_callback" or not isinstance(event, dict) or not team_id or not event_id:
        return
    if not _wanted(event) or not _seen.first_time(event_id):
        return
    if event.get("user") and _PER_SLACK_USER.hit(f"{team_id}/{event['user']}") > 0:
        return
    if not _waiting.acquire(blocking=False):
        logger.error("Too many Slack messages are waiting; one was dropped")
        return
    try:
        future = _pool.submit(_handle, payload)
    except RuntimeError:  # shutting down
        _waiting.release()
        return
    future.add_done_callback(lambda _: _waiting.release())


def stop() -> None:
    """Finishes the answers being prepared (app shutdown)."""
    _pool.shutdown(wait=True, cancel_futures=True)


def _handle(payload: dict) -> None:
    event, team_id = payload["event"], payload["team_id"]
    try:
        if event["type"] in ("app_uninstalled", "tokens_revoked"):
            _removed(event, team_id, payload.get("event_time"))
            return
        connection = slack_crud.for_team(team_id)
        if connection is None:
            return  # nobody connected this workspace, or no longer
        if event["type"] == "app_mention":
            _point_to_private_message(connection, event)
        else:
            _answer(connection, event)
    except SlackError as e:
        logger.warning("Could not answer in Slack workspace %s: %s", team_id, e)
    except Exception:
        logger.exception("Could not handle a Slack %s event", event.get("type"))


def _removed(event: dict, team_id: str, event_time) -> None:
    if event["type"] == "tokens_revoked" and not (event.get("tokens") or {}).get("bot"):
        return  # only someone's own token, which this app doesn't use
    gone = slack_crud.remove_team(team_id, float(event_time or time.time()))
    if gone:
        audit.record(None, "company.slack_disconnected", company_id=gone["company_id"], target_type="company",
                     target_id=gone["company_id"], target_label=gone["team_name"], details={"by": "slack"})


def question_text(raw: str | None) -> str:
    """A Slack message as the person typed it: links and escapes undone, mentions removed."""
    value = re.sub(r"<[@!][^>]*>", " ", raw or "")
    value = re.sub(r"<#[^>|]*\|([^>]*)>", r"#\1", value)
    value = re.sub(r"<(?:mailto:|tel:)?[^>|]*\|([^>]*)>", r"\1", value)
    value = re.sub(r"<([^>]*)>", r"\1", value)
    value = value.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    return re.sub(r"[ \t]+", " ", value).strip()


def _escape(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _confirmed_email(connection: dict, token: str, slack_user: str) -> str | None:
    """The person's email, if Slack confirmed it and they belong to the connected workspace."""
    person = _call("users.info", token, form={"user": slack_user}).get("user") or {}
    if person.get("deleted") or person.get("is_bot") or person.get("is_stranger") or person.get("is_external"):
        return None
    teams = {person.get("team_id"), *((person.get("enterprise_user") or {}).get("teams") or [])}
    if connection["team_id"] not in teams or person.get("is_email_confirmed") is not True:
        return None
    return (person.get("profile") or {}).get("email")


def message_for(reply: asking.Reply) -> dict:
    """A reply as a Slack message: the answer, then its sources, notes and link in small print."""
    answer = reply.text if len(reply.text) <= _MAX_ANSWER_CHARS else reply.text[:_MAX_ANSWER_CHARS].rstrip() + "…"
    small = []
    if reply.sources:
        names = " · ".join(_escape(name) for name in reply.sources)
        small.append(f"*{asking.text('sources', reply.language)}:* {names}")
    small += [_escape(note) for note in reply.notes]
    if reply.link:
        small.append(f"<{asking.assistant_url()}|{asking.text('open_leadger', reply.language)}>")
    blocks = [{"type": "markdown", "text": answer}]
    if small:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": line[:2900]} for line in small]})
    # `text` is what a notification shows.
    return {"text": _escape(answer[:_MAX_NOTIFICATION_CHARS]), "blocks": blocks, "unfurl_links": False}


def _send(token: str, channel: str, thread: str | None, message: dict) -> str | None:
    body = {"channel": channel, **message, **({"thread_ts": thread} if thread else {})}
    return _call("chat.postMessage", token, body=body).get("ts")


def _answer(connection: dict, event: dict) -> None:
    token = _token(connection)
    channel, thread = event["channel"], event.get("thread_ts")
    question = question_text(event.get("text"))
    language = reply_language(question)

    def say(key: str, **values) -> str | None:
        return _send(token, channel, thread, {"text": asking.text(key, language, **values), "unfurl_links": False})

    if not asking.plan_includes(connection["plan"], SLACK):
        say("plan", url=asking.assistant_url())
        return
    member = asking.find_member(connection["company_id"], _confirmed_email(connection, token, event["user"]))
    if member is None:
        say("unknown_person")
        return
    if not question:
        say("text_only")
        return

    # An answer takes a few seconds; small talk doesn't.
    waiting = None
    if small_talk_reply(question) is None and len(question) <= asking.MAX_QUESTION_CHARS:
        try:
            waiting = say("looking")
        except SlackError as e:
            logger.info("Could not show that an answer is being prepared: %s", e)
    message = message_for(asking.ask(member, question, asking.session_for("slack", connection["team_id"], channel, thread)))
    if waiting:
        try:
            _call("chat.update", token, body={"channel": channel, "ts": waiting, **message})
            return
        except SlackError as e:
            logger.info("Could not replace the waiting message: %s", e)
    _send(token, channel, thread, message)


def _point_to_private_message(connection: dict, event: dict) -> None:
    """Only the person who mentioned the app sees this."""
    language = reply_language(question_text(event.get("text")))
    body = {"channel": event["channel"], "user": event["user"], "text": asking.text("ask_privately", language)}
    if event.get("thread_ts"):
        body["thread_ts"] = event["thread_ts"]
    _call("chat.postEphemeral", _token(connection), body=body)
