"""Asking from Slack (app/chat_apps/, app/routes/slack_route.py): connecting a workspace, checking that
events come from Slack, who gets an answer, and what is sent back. Slack itself is a fake HTTP
transport and the database is mocked; tests/test_slack_db.py covers the queries."""
import hashlib
import hmac
import json
import os
import time
import unittest
from datetime import datetime, timezone
from unittest import mock
from urllib.parse import parse_qs, parse_qsl, urlparse

from tests import support  # noqa: F401  (must run before any `app` import)

import httpx  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import audit, usage_limits  # noqa: E402
from app.auth.user_auth import AuthenticatedUser, get_current_user  # noqa: E402
from app.chat_apps import asking, slack  # noqa: E402
from app.database.crud import chat_app_crud, plan_crud, slack_crud  # noqa: E402
from app.rate_limit import SlidingWindow  # noqa: E402
from app.routes.slack_route import slack_route  # noqa: E402

COMPANY = "11111111-1111-4111-8111-111111111111"
OTHER_COMPANY = "22222222-2222-4222-8222-222222222222"
ADMIN = "33333333-3333-4333-8333-333333333333"
SARA = "44444444-4444-4444-8444-444444444444"
KEY = Fernet.generate_key().decode()
SECRET = "test-signing-secret"
ENV = {"SLACK_CLIENT_ID": "111.222", "SLACK_CLIENT_SECRET": "client-secret", "SLACK_SIGNING_SECRET": SECRET,
       "SLACK_TOKEN_KEY": KEY}
TOKEN = "xoxb-test-token"


def person(user_id=SARA, role="employee", company=COMPANY):
    return {"user_id": user_id, "company_id": company, "full_name": "Sara Ali", "email": "sara@acme.example",
            "role": role, "phone": None}


def connection(**changes):
    return {"company_id": COMPANY, "team_id": "T1", "team_name": "Acme", "bot_user_id": "UBOT",
            "bot_token": Fernet(KEY.encode()).encrypt(TOKEN.encode()).decode(), "connected_by": ADMIN,
            "connected_at": datetime(2026, 12, 1, tzinfo=timezone.utc), "plan": "max", **changes}


class FakeSlack:
    """Answers Web API calls and keeps them: [(method, parameters, authorization)]."""

    def __init__(self):
        self.calls = []
        self.user = {"id": "U1", "team_id": "T1", "deleted": False, "is_bot": False, "is_email_confirmed": True,
                     "profile": {"email": "sara@acme.example"}}
        self.replies = {}

    def __call__(self, request):
        method = request.url.path.rsplit("/", 1)[1]
        json_body = "json" in request.headers["content-type"]
        params = json.loads(request.content) if json_body else dict(parse_qsl(request.content.decode()))
        self.calls.append((method, params, request.headers.get("authorization")))
        reply = self.replies.get(method)
        if isinstance(reply, list):
            reply = reply.pop(0)
        if isinstance(reply, httpx.Response):
            return reply
        default = {"users.info": {"ok": True, "user": self.user}, "chat.postMessage": {"ok": True, "ts": "100.1"}}
        return httpx.Response(200, json=reply or default.get(method, {"ok": True}))

    def sent(self, method):
        return [params for name, params, _ in self.calls if name == method]


class SlackCase(unittest.TestCase):
    def setUp(self):
        self.patch_env(ENV)
        self.slack = FakeSlack()
        self.patch(slack, "_http", httpx.Client(transport=httpx.MockTransport(self.slack)))
        self.patch(slack, "_seen", slack.SeenEvents())
        self.for_team = self.patch(slack_crud, "for_team", mock.MagicMock(return_value=connection()))
        self.find = self.patch(chat_app_crud, "member_by_email",
                               mock.MagicMock(return_value={"profile": person(), "namespace": "acme"}))
        self.turns = self.patch(chat_app_crud, "recent_turns", mock.MagicMock(return_value=[]))
        self.chat = self.patch(asking, "employee_chat", mock.MagicMock(return_value={
            "answer": "You get **25 days**.", "confidence": 0.9, "cached": False,
            "sources": [{"document_id": "d", "filename": "Leave <2026>.pdf", "sections": []}]}))

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)
        return value

    def patch_env(self, values):
        p = mock.patch.dict(os.environ, values)
        p.start()
        self.addCleanup(p.stop)

    def message(self, text="How many leave days do I get?", **changes):
        event = {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1", "text": text, "ts": "99.1", **changes}
        return {"type": "event_callback", "team_id": "T1", "event_id": "Ev1", "event_time": 1_790_000_000, "event": event}


class SignatureTests(SlackCase):
    def test_slacks_own_example(self):
        # The worked example in Slack's documentation of request signing.
        body = (b"token=xyzz0WbapA4vBCDEFasx0q6G&team_id=T1DC2JH3J&team_domain=testteamnow&channel_id=G8PSS9T3V&"
                b"channel_name=foobar&user_id=U2CERLKJA&user_name=roadrunner&command=%2Fwebhook-collect&text=&"
                b"response_url=https%3A%2F%2Fhooks.slack.com%2Fcommands%2FT1DC2JH3J%2F397700885554%2F96rGlfmibIGlgcZRskXaIFfN&"
                b"trigger_id=398738663015.47445629121.803a0bc887a14d10d2c447fce8b6703c")
        self.patch_env({"SLACK_SIGNING_SECRET": "8f742231b10e8888abcd99yyyzzz85a5"})
        signature = "v0=a2114d57b48eac39b9ad189dd8316235a7b4a8d21a10bd27519666489c69b503"
        self.assertTrue(slack.verify_signature("1531420618", signature, body, now=1531420620))
        self.assertFalse(slack.verify_signature("1531420618", signature, body + b"x", now=1531420620))

    def test_old_missing_or_malformed_requests_are_refused(self):
        body, now = b"{}", 1_790_000_000

        def sign(timestamp):
            return "v0=" + hmac.new(SECRET.encode(), f"v0:{timestamp}:{{}}".encode(), hashlib.sha256).hexdigest()

        self.assertTrue(slack.verify_signature(str(now), sign(now), body, now=now + 299))
        self.assertFalse(slack.verify_signature(str(now), sign(now), body, now=now + 301))
        self.assertFalse(slack.verify_signature(str(now), sign(now), body, now=now - 301))
        for timestamp, signature in ((None, sign(now)), (str(now), None), ("abc", sign("abc")), (str(now), "v0=é")):
            self.assertFalse(slack.verify_signature(timestamp, signature, body, now=now))
        self.patch_env({"SLACK_SIGNING_SECRET": ""})
        self.assertFalse(slack.verify_signature(str(now), sign(now), body, now=now))


class EventsEndpointTests(SlackCase):
    def setUp(self):
        super().setUp()
        self.handled = []
        self.patch(slack, "_handle", self.handled.append)
        app = FastAPI()
        app.include_router(slack_route)
        self.client = TestClient(app)

    def post(self, payload, secret=SECRET, headers=None):
        body = json.dumps(payload).encode()
        now = str(int(time.time()))
        signature = "v0=" + hmac.new(secret.encode(), b"v0:" + now.encode() + b":" + body, hashlib.sha256).hexdigest()
        response = self.client.post("/slack/events", content=body, headers={
            "X-Slack-Request-Timestamp": now, "X-Slack-Signature": signature, **(headers or {})})
        for _ in range(100):  # the worker thread
            if slack._waiting._value == 100:
                break
            time.sleep(0.01)
        return response

    def test_slack_can_check_the_address(self):
        response = self.post({"type": "url_verification", "challenge": "abc"})
        self.assertEqual((response.status_code, response.json()), (200, {"challenge": "abc"}))
        self.assertEqual(self.post({"type": "url_verification", "challenge": "abc"}, secret="wrong").status_code, 401)

    def test_a_forged_event_is_never_handled(self):
        self.assertEqual(self.post(self.message(), secret="wrong").status_code, 401)
        self.assertEqual(self.handled, [])

    def test_a_repeated_event_is_handled_once(self):
        for _ in range(3):
            self.assertEqual(self.post(self.message(), headers={"X-Slack-Retry-Num": "1"}).status_code, 200)
        self.assertEqual(len(self.handled), 1)

    def test_only_questions_from_people_are_handled(self):
        ignored = [{"bot_id": "B1"}, {"user": None}, {"subtype": "message_changed"}, {"subtype": "message_deleted"},
                   {"channel_type": "channel"}, {"channel_type": "mpim"}, {"type": "reaction_added"}]
        for i, change in enumerate(ignored):
            with self.subTest(change=change):
                self.assertEqual(self.post({**self.message(**change), "event_id": f"Ev{i}"}).status_code, 200)
                self.assertEqual(self.handled, [])

    def test_a_flood_from_one_person_is_dropped_before_any_lookup(self):
        self.patch(slack, "_PER_SLACK_USER", SlidingWindow(2, 60))
        for i in range(5):
            self.assertEqual(self.post({**self.message(), "event_id": f"Ev{i}"}).status_code, 200)
        self.assertEqual(len(self.handled), 2)

    def test_large_or_unreadable_bodies(self):
        self.assertEqual(self.post({"x": "a" * 1_000_001}).status_code, 413)
        self.assertEqual(self.post(["not", "an", "object"]).status_code, 400)

    def test_nothing_is_served_until_slack_is_set_up(self):
        for name in ENV:
            with self.subTest(missing=name), mock.patch.dict(os.environ, {name: ""}):
                self.assertEqual(self.post(self.message()).status_code, 404)
        with mock.patch.dict(os.environ, {"SLACK_TOKEN_KEY": "not-a-key"}):
            self.assertFalse(slack.configured())


class SeenEventsTests(unittest.TestCase):
    def test_events_are_forgotten_after_a_while(self):
        now = [0.0]
        seen = slack.SeenEvents(seconds=10, clock=lambda: now[0])
        self.assertTrue(seen.first_time("a"))
        now[0] = 9
        self.assertFalse(seen.first_time("a"))
        now[0] = 11
        self.assertTrue(seen.first_time("b"))
        self.assertEqual(list(seen._seen), ["b"])
        self.assertTrue(seen.first_time("a"))


class AnswerTests(SlackCase):
    def test_a_member_gets_the_answer_with_its_sources(self):
        slack._handle(self.message())
        self.assertEqual([c[0] for c in self.slack.calls], ["users.info", "chat.postMessage", "chat.update"])
        self.assertTrue(all(c[2] == f"Bearer {TOKEN}" for c in self.slack.calls))
        self.find.assert_called_once_with(COMPANY, "sara@acme.example")
        caller = self.chat.call_args.kwargs["current_user"]
        self.assertIsInstance(caller, AuthenticatedUser)
        self.assertEqual((caller.id, caller.company_id, caller.role, caller.namespace), (SARA, COMPANY, "employee", "acme"))
        update = self.slack.sent("chat.update")[0]
        self.assertEqual((update["channel"], update["ts"]), ("D1", "100.1"))
        self.assertEqual(update["blocks"][0], {"type": "markdown", "text": "You get **25 days**."})
        self.assertEqual(update["blocks"][1]["elements"], [{"type": "mrkdwn", "text": "*Sources:* Leave &lt;2026&gt;.pdf"}])

    def test_people_who_are_not_members_never_reach_the_assistant(self):
        refused = [{"is_email_confirmed": False}, {"is_email_confirmed": None}, {"team_id": "T2"}, {"is_stranger": True},
                   {"is_external": True}, {"deleted": True}, {"is_bot": True}, {"profile": {}}]
        self.find.side_effect = lambda company, email: self.fail("looked up")
        for change in refused:
            with self.subTest(change=change):
                self.slack.calls.clear()
                original, self.slack.user = self.slack.user, {**self.slack.user, **change}
                slack._handle(self.message())
                self.slack.user = original
                self.assertIn("can't match you", self.slack.sent("chat.postMessage")[0]["text"])
        self.find.side_effect, self.find.return_value = None, None  # confirmed, but nobody's email here
        self.slack.calls.clear()
        slack._handle(self.message("كم يوم إجازة لدي؟"))
        self.assertIn("بريدهم", self.slack.sent("chat.postMessage")[0]["text"])
        self.chat.assert_not_called()

    def test_someone_from_another_workspace_of_the_same_organization_must_be_in_this_one(self):
        self.slack.user = {**self.slack.user, "team_id": "T9", "enterprise_user": {"teams": ["T1", "T9"]}}
        slack._handle(self.message())
        self.chat.assert_called_once()

    def test_a_workspace_nobody_connected_gets_silence(self):
        self.for_team.return_value = None
        slack._handle(self.message())
        self.assertEqual(self.slack.calls, [])

    def test_a_company_that_left_max_is_told_so(self):
        self.patch(usage_limits, "_ENABLED", True)
        self.for_team.return_value = connection(plan="pro")
        slack._handle(self.message())
        self.assertIn("/assistant", self.slack.sent("chat.postMessage")[0]["text"])
        self.assertEqual(self.slack.sent("users.info"), [])
        self.chat.assert_not_called()

    def test_small_talk_has_no_waiting_message(self):
        slack._handle(self.message("hello"))
        self.assertEqual([c[0] for c in self.slack.calls], ["users.info", "chat.postMessage"])

    def test_a_message_without_text(self):
        slack._handle(self.message("", subtype="file_share"))
        self.assertIn("only read text", self.slack.sent("chat.postMessage")[0]["text"])
        self.chat.assert_not_called()

    def test_threads_are_answered_in_the_thread_and_are_their_own_conversation(self):
        slack._handle(self.message())
        slack._handle(self.message(thread_ts="50.1"))
        slack._handle(self.message())
        first, thread, again = [c.kwargs["session_id"] for c in self.chat.call_args_list]
        self.assertEqual(first, again)
        self.assertNotEqual(first, thread)
        self.assertEqual([m.get("thread_ts") for m in self.slack.sent("chat.postMessage")], [None, "50.1", None])

    def test_the_answer_is_sent_even_when_the_waiting_message_cannot_be_replaced(self):
        self.slack.replies["chat.update"] = {"ok": False, "error": "message_not_found"}
        slack._handle(self.message())
        self.assertIn("blocks", self.slack.sent("chat.postMessage")[-1])

    def test_slack_asking_for_a_pause_is_respected_once(self):
        self.slack.replies["users.info"] = [httpx.Response(429, headers={"Retry-After": "0"}, json={"ok": False}), None]
        slack._handle(self.message())
        self.assertEqual(len(self.slack.sent("users.info")), 2)
        self.chat.assert_called_once()

    def test_a_mention_in_a_channel_is_answered_only_to_that_person_and_without_an_answer(self):
        slack._handle(self.message("<@UBOT> what is Sara's salary?", type="app_mention", channel="C1", channel_type=None))
        self.assertEqual([c[0] for c in self.slack.calls], ["chat.postEphemeral"])
        self.assertEqual(self.slack.calls[0][1]["user"], "U1")
        self.chat.assert_not_called()

    def test_failures_never_escape_or_log_the_token(self):
        self.slack.replies["users.info"] = {"ok": False, "error": "account_inactive"}
        with self.assertLogs("app.chat_apps.slack", "WARNING") as logs:
            slack._handle(self.message())
        self.assertIn("account_inactive", logs.output[0])
        self.assertNotIn(TOKEN, str(logs.output))
        self.for_team.side_effect = RuntimeError("database down")
        with self.assertLogs("app.chat_apps.slack", "ERROR"):
            slack._handle(self.message())

    def test_removing_the_app_in_slack_disconnects_the_company(self):
        remove = self.patch(slack_crud, "remove_team", mock.MagicMock(return_value=connection()))
        record = self.patch(audit, "record", mock.MagicMock())
        slack._handle(self.message(type="app_uninstalled"))
        remove.assert_called_once_with("T1", 1_790_000_000.0)
        self.assertEqual(record.call_args.args, (None, "company.slack_disconnected"))
        remove.reset_mock()
        slack._handle(self.message(type="tokens_revoked", tokens={"oauth": ["U1"]}))
        remove.assert_not_called()
        slack._handle(self.message(type="tokens_revoked", tokens={"bot": ["UBOT"]}))
        remove.assert_called_once()

    def test_slack_markup_is_undone(self):
        for raw, expected in (("<@U1> hi", "hi"), ("a &lt; b &amp; c", "a < b & c"), ("see <https://x.test|this>", "see this"),
                              ("<https://x.test>", "https://x.test"), ("in <#C1|general>", "in #general"),
                              ("<!here>  leave\nline 2", "leave\nline 2"), (None, "")):
            with self.subTest(raw=raw):
                self.assertEqual(slack.question_text(raw), expected)

    def test_long_answers_fit_in_one_message(self):
        message = slack.message_for(asking.Reply("x" * 20_000, "en"))
        self.assertLess(len(message["blocks"][0]["text"]), 12_000)
        self.assertLess(len(message["text"]), 400)


class AskingTests(SlackCase):
    def ask(self, question="How many leave days?"):
        member = asking.find_member(COMPANY, "sara@acme.example")
        return asking.ask(member, question, asking.session_for("slack", "T1", "D1", None))

    def test_earlier_turns_are_passed_on_and_not_required(self):
        self.turns.return_value = [{"question": "Leave?", "answer": "25 days"}]
        self.ask("and for part time?")
        history = self.chat.call_args.kwargs["context"].history
        self.assertEqual([(t.question, t.answer) for t in history], [("Leave?", "25 days")])
        self.turns.side_effect = RuntimeError("down")
        with self.assertLogs("app.chat_apps.asking", "ERROR"):
            self.assertEqual(self.ask().text, "You get **25 days**.")

    def test_a_weak_answer_says_so_and_links_to_leadger(self):
        self.chat.return_value = {**self.chat.return_value, "confidence": 0.2}
        reply = self.ask()
        self.assertTrue(reply.link)
        self.assertIn("check it with HR", reply.notes[0])
        self.assertIn("/assistant|Open Leadger>", slack.message_for(reply)["blocks"][1]["elements"][-1]["text"])

    def test_hrs_approved_answer_is_marked(self):
        self.chat.return_value = {"answer": "25", "confidence": 1.0, "sources": [], "approved": {"answer_id": "a"}}
        self.assertEqual(self.ask().notes, ["Answer approved by HR"])

    def test_refusals_become_messages_in_the_persons_language(self):
        daily = HTTPException(429, detail={"code": "daily_question_limit", "message": "x"})
        for error, part in ((daily, "tomorrow"), (HTTPException(503, detail="x"), "went wrong"), (RuntimeError("x"), "went wrong")):
            self.chat.side_effect = error
            with self.subTest(error=error):
                self.assertIn(part, self.ask().text)
        self.chat.side_effect = daily
        self.assertIn("غدًا", self.ask("كم يوم إجازة لدي؟").text)
        with mock.patch.object(asking, "check_chat", side_effect=HTTPException(429, detail="x")):
            self.assertIn("short time", self.ask().text)
        self.chat.reset_mock()
        self.assertIn("1000", self.ask("x " * 600).text)
        self.chat.assert_not_called()

    def test_through_the_real_chat_endpoint(self):
        from app.routes import employee_assistant_route as route
        saved = self.patch(route, "_persist_and_analyse", mock.MagicMock())
        self.patch(route, "_analysis_pool", mock.MagicMock(submit=lambda fn, *a, **k: fn(*a, **k)))
        search = self.patch(route.retrieval, "pinecone_query", mock.MagicMock(return_value=[]))
        access = self.patch(route.document_access, "for_person", mock.MagicMock(return_value="sara's documents"))
        self.patch(asking, "employee_chat", route.employee_chat)
        self.assertIn("HR", self.ask("Is there a gym allowance?").text)
        # Searched as this member: their company's documents, and only those they may see.
        self.assertEqual(search.call_args.kwargs["employee_namespace"], "acme")
        self.assertEqual(search.call_args.kwargs["access"], "sara's documents")
        self.assertEqual(access.call_args.args, (COMPANY, SARA, "employee"))
        self.assertEqual(saved.call_args.args[0], COMPANY)
        self.assertEqual(saved.call_args.args[2:4], (SARA, "Is there a gym allowance?"))
        self.assertTrue(self.ask("hello").text)
        self.assertEqual(search.call_count, 1)

    def test_every_text_is_in_both_languages(self):
        for key, texts in asking.TEXTS.items():
            self.assertEqual(set(texts), {"en", "ar"}, key)


class ConnectTests(SlackCase):
    def setUp(self):
        super().setUp()
        self.stored = None
        self.patch(slack_crud, "for_company", lambda company: self.stored if company == COMPANY else None)
        self.save = self.patch(slack_crud, "save", mock.MagicMock(side_effect=self._save))
        self.patch(audit, "record", mock.MagicMock())
        self.admin = person(ADMIN, "admin")
        self.slack.replies["oauth.v2.access"] = {
            "ok": True, "access_token": TOKEN, "token_type": "bot", "bot_user_id": "UBOT",
            "team": {"id": "T1", "name": "Acme"}, "is_enterprise_install": False}
        app = FastAPI()
        app.include_router(slack_route)
        app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
            id=self.admin["user_id"], session_id="s", _profile=self.admin)
        self.client = TestClient(app)

    def _save(self, company_id, team_id, team_name, bot_user_id, bot_token, connected_by):
        self.stored = connection(company_id=company_id, team_id=team_id, team_name=team_name, bot_token=bot_token)
        return self.stored

    def start(self):
        response = self.client.post("/company/slack/connect")
        self.assertEqual(response.status_code, 200, response.text)
        return parse_qs(urlparse(response.json()["url"]).query)

    def complete(self, state):
        return self.client.post("/company/slack/complete", json={"code": "c1", "state": state})

    def test_connecting(self):
        query = self.start()
        self.assertEqual(query["client_id"], ["111.222"])
        self.assertEqual(set(query["scope"][0].split(",")), set(slack.SCOPES))
        response = self.complete(query["state"][0])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["connection"]["team_name"], "Acme")
        self.assertNotIn("token", response.text)
        self.assertEqual(self.slack.sent("oauth.v2.access")[0]["redirect_uri"], query["redirect_uri"][0])
        stored = self.save.call_args.args[4]
        self.assertNotIn(TOKEN, stored)
        self.assertEqual(slack._token({"bot_token": stored}), TOKEN)
        self.assertNotIn("token", self.client.get("/company/slack").text)

    def test_a_state_works_only_for_the_admin_and_company_it_was_made_for(self):
        state = self.start()["state"][0]
        for other in (person(SARA, "admin"), person(ADMIN, "admin", OTHER_COMPANY)):
            self.admin = other
            self.assertEqual(self.complete(state).status_code, 400)
        self.admin = person(ADMIN, "admin")
        self.assertEqual(self.complete("made-up").status_code, 400)
        old = Fernet(KEY.encode()).encrypt_at_time(json.dumps({"c": COMPANY, "u": ADMIN}).encode(), int(time.time()) - 601)
        self.assertEqual(self.complete(old.decode()).status_code, 400)
        self.assertEqual(self.slack.calls, [])
        self.save.assert_not_called()

    def test_refused_connections(self):
        good = self.slack.replies["oauth.v2.access"]
        for change in ({"ok": False, "error": "invalid_code"}, {"team": None, "is_enterprise_install": True},
                       {"token_type": "user"}, {"refresh_token": "xoxe-1", "expires_in": 43200}):
            with self.subTest(change=change):
                self.slack.replies["oauth.v2.access"] = {**good, **change}
                self.assertEqual(self.complete(self.start()["state"][0]).status_code, 400)
        self.save.assert_not_called()
        self.slack.replies["oauth.v2.access"] = good
        self.save.side_effect = slack_crud.TeamTaken()
        response = self.complete(self.start()["state"][0])
        self.assertEqual(response.status_code, 400)
        self.assertIn("another Leadger workspace", response.json()["detail"])

    def test_connecting_a_different_slack_workspace_removes_the_app_from_the_old_one(self):
        self.stored = connection(team_id="T0")
        self.assertEqual(self.complete(self.start()["state"][0]).status_code, 200)
        self.assertEqual(len(self.slack.sent("apps.uninstall")), 1)
        self.assertEqual(self.complete(self.start()["state"][0]).status_code, 200)  # the same one again
        self.assertEqual(len(self.slack.sent("apps.uninstall")), 1)

    def test_disconnecting_works_on_any_plan_and_when_slack_fails(self):
        self.patch(usage_limits, "_ENABLED", True)
        self.patch(plan_crud, "get_company_plan_key", mock.MagicMock(return_value="free"))
        self.stored = connection()
        self.assertFalse(self.client.get("/company/slack").json()["plan_allows"])
        self.assertEqual(self.client.post("/company/slack/connect").status_code, 403)
        remove = self.patch(slack_crud, "remove", mock.MagicMock(return_value=self.stored))
        self.slack.replies["apps.uninstall"] = {"ok": False, "error": "token_revoked"}
        response = self.client.delete("/company/slack")
        self.assertEqual((response.status_code, response.json()["connection"]), (200, None))
        remove.assert_called_once_with(COMPANY)

    def test_only_admins(self):
        for role in ("employee", "hr"):
            self.admin = person(SARA, role)
            for method, path in (("GET", "/company/slack"), ("DELETE", "/company/slack"), ("POST", "/company/slack/connect"),
                                 ("POST", "/company/slack/complete")):
                with self.subTest(role=role, path=path):
                    response = self.client.request(method, path, json={"code": "c", "state": "s"})
                    self.assertEqual(response.status_code, 403)

    def test_without_the_server_settings(self):
        self.patch_env({"SLACK_CLIENT_ID": ""})
        self.assertFalse(self.client.get("/company/slack").json()["available"])
        self.assertEqual(self.client.post("/company/slack/connect").status_code, 409)


if __name__ == "__main__":
    unittest.main()
