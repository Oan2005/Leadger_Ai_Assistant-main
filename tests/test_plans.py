"""Plan limits without a database: app/plans.py, app/usage_limits.py, and the routes that apply them
(daily questions in the chat routes, the usage page, the document list) with the counters mocked.
The SQL behind the counters is tested against PostgreSQL in tests/test_plans_db.py."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import plans, usage_limits  # noqa: E402
from app.auth import user_auth  # noqa: E402
from app.RAG.vector_database.llm_response import LLM  # noqa: E402
from app.routes import Admin_document_operations as uploads  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402
from app.routes import plan_route  # noqa: E402
from scripts import set_plan  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DOCS = [{"text": "Annual leave is 21 days.", "document_id": "doc-1", "chunk_index": 0, "retrieval_score": 0.9}]


def app_with(router, overrides) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides.update(overrides)
    return TestClient(app)


def limits_on(test: unittest.TestCase):
    """support.py turns plan limits off for every other suite; these tests turn them back on."""
    p = mock.patch.object(usage_limits, "_ENABLED", True)
    p.start()
    test.addCleanup(p.stop)


class PlanCatalogueTests(unittest.TestCase):
    def test_each_plan_gives_more_than_the_one_below(self):
        free, pro, max_ = plans.PLANS["free"], plans.PLANS["pro"], plans.PLANS["max"]
        self.assertLess(free.questions_per_day, pro.questions_per_day)
        self.assertLess(pro.questions_per_day, max_.questions_per_day)
        self.assertLess(free.chunks, pro.chunks)
        self.assertLess(pro.chunks, max_.chunks)
        self.assertLess(free.members, pro.members)
        self.assertIsNone(max_.members, "Max has unlimited members")

    def test_unknown_or_missing_plan_gets_the_default_not_unlimited(self):
        for key in (None, "", "enterprise"):
            with self.subTest(key=key):
                self.assertEqual(plans.get_plan(key).key, plans.DEFAULT_PLAN)
        self.assertEqual(plans.get_plan("MAX").key, "max")

    def test_catalogue_is_cheapest_first_and_plain_data(self):
        catalogue = plans.plan_catalogue()
        self.assertEqual([p["key"] for p in catalogue], ["free", "pro", "max"])
        self.assertEqual(set(catalogue[0]), {"key", "name", "questions_per_day", "chunks", "members", "features"})
        json.dumps(catalogue)

    def test_migration_default_matches_the_code_default(self):
        sql = (ROOT / "app" / "database" / "migrations" / "008_company_plans.sql").read_text(encoding="utf-8")
        self.assertIn(f"SET DEFAULT '{plans.DEFAULT_PLAN}'", sql)
        for key in plans.PLANS:
            self.assertIn(f"'{key}'", sql)


class ResetTimeTests(unittest.TestCase):
    def test_the_day_resets_at_the_next_midnight_utc(self):
        now = datetime(2026, 12, 24, 23, 59, tzinfo=timezone.utc)
        self.assertEqual(usage_limits.today_utc(now), date(2026, 12, 24))
        self.assertEqual(usage_limits.next_reset(now), datetime(2026, 12, 25, tzinfo=timezone.utc))

    def test_a_local_time_is_counted_in_utc(self):
        riyadh = timezone(timedelta(hours=3))
        now = datetime(2026, 12, 25, 1, 30, tzinfo=riyadh)  # still the 24th in UTC
        self.assertEqual(usage_limits.today_utc(now), date(2026, 12, 24))


class ReserveQuestionTests(unittest.TestCase):
    def setUp(self):
        limits_on(self)
        self.crud = mock.patch.object(usage_limits, "plan_crud").start()
        self.addCleanup(mock.patch.stopall)
        self.crud.get_company_plan_key.return_value = "free"

    def test_counted_question_can_be_given_back_once(self):
        self.crud.reserve_question.return_value = True
        reservation = usage_limits.reserve_question("company-1")
        day = self.crud.reserve_question.call_args.args[1]
        reservation.release()
        reservation.release()
        self.crud.release_question.assert_called_once_with("company-1", day)

    def test_limit_reached_is_a_429_with_a_code_the_frontend_can_translate(self):
        self.crud.reserve_question.return_value = False
        with self.assertRaises(HTTPException) as caught:
            usage_limits.reserve_question("company-1")
        err = caught.exception
        self.assertEqual(err.status_code, 429)
        self.assertEqual(err.detail["code"], "daily_question_limit")
        self.assertEqual(err.detail["limit"], plans.PLANS["free"].questions_per_day)
        self.assertTrue(err.detail["resets_at"].endswith("T00:00:00Z"))
        self.assertGreater(int(err.headers["Retry-After"]), 0)
        self.assertLessEqual(int(err.headers["Retry-After"]), 24 * 3600)

    def test_a_database_error_lets_the_question_through(self):
        self.crud.reserve_question.side_effect = RuntimeError("db down")
        with self.assertLogs("app.usage_limits", "ERROR"):
            reservation = usage_limits.reserve_question("company-1")
        reservation.release()
        self.crud.release_question.assert_not_called()

    def test_turned_off_nothing_is_counted(self):
        with mock.patch.object(usage_limits, "_ENABLED", False):
            usage_limits.reserve_question("company-1").release()
        self.crud.reserve_question.assert_not_called()
        self.crud.release_question.assert_not_called()

    def test_a_failed_release_is_logged_not_raised(self):
        self.crud.reserve_question.return_value = True
        self.crud.release_question.side_effect = RuntimeError("db down")
        with self.assertLogs("app.usage_limits", "ERROR"):
            usage_limits.reserve_question("company-1").release()


class MemberLimitTests(unittest.TestCase):
    def setUp(self):
        limits_on(self)
        self.crud = mock.patch.object(usage_limits, "plan_crud").start()
        self.addCleanup(mock.patch.stopall)
        self.crud.get_company_plan_key.return_value = "free"  # 10 members

    def test_invitations_count_people_and_pending_invitations(self):
        self.crud.member_usage.return_value = (7, 2)
        usage_limits.ensure_member_capacity("company-1", invite_email="new@acme.example.com")  # 10th seat
        self.crud.member_usage.assert_called_with("company-1", exclude_email="new@acme.example.com")

        self.crud.member_usage.return_value = (8, 2)
        with self.assertRaises(HTTPException) as caught:
            usage_limits.ensure_member_capacity("company-1", invite_email="new@acme.example.com")
        self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(caught.exception.detail["code"], "member_limit")
        self.assertEqual(caught.exception.detail["limit"], 10)

    def test_joining_is_refused_only_when_the_workspace_is_full(self):
        self.crud.member_usage.return_value = (9, 5)  # pending invitations don't block an accepted one
        usage_limits.ensure_room_to_join("company-1")
        self.crud.member_usage.return_value = (10, 0)
        with self.assertRaises(HTTPException) as caught:
            usage_limits.ensure_room_to_join("company-1")
        self.assertEqual((caught.exception.status_code, caught.exception.detail["code"]), (403, "workspace_full"))

    def test_unlimited_plans_skip_the_count(self):
        self.crud.get_company_plan_key.return_value = "max"
        usage_limits.ensure_member_capacity("company-1", invite_email="x@y.example.com")
        usage_limits.ensure_room_to_join("company-1")
        self.crud.member_usage.assert_not_called()

    def test_a_database_error_lets_the_invitation_through(self):
        self.crud.member_usage.side_effect = RuntimeError("db down")
        with self.assertLogs("app.usage_limits", "ERROR"):
            usage_limits.ensure_member_capacity("company-1", invite_email="x@y.example.com")
        with self.assertLogs("app.usage_limits", "ERROR"):
            usage_limits.ensure_room_to_join("company-1")


class FakeStream:
    def __init__(self, text):
        self.chunks = [SimpleNamespace(model="m", usage=None, choices=[SimpleNamespace(delta=SimpleNamespace(content=text))]),
                       SimpleNamespace(model="m", usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1), choices=[])]

    def __iter__(self):
        return iter(self.chunks)

    def close(self):
        pass


class ChatDailyLimitTests(unittest.TestCase):
    """The chat routes count a question only when the LLM is asked (or a cached answer served)."""

    def setUp(self):
        self.client = app_with(chat.employee_router, {user_auth.get_current_user: lambda: SimpleNamespace(id="user-1")})
        self.docs = DOCS
        self.reservation = mock.MagicMock()
        self.reserve = mock.MagicMock(return_value=self.reservation)
        for target, value in (
            ("_retrieve", mock.MagicMock(side_effect=lambda q, *a: ("company-1", "user-1", self.docs, None, q, None))),
            ("_analysis_pool", mock.MagicMock()),
            ("reserve_question", self.reserve),
            ("caller_profile", mock.MagicMock(return_value={"user_id": "user-1", "company_id": "company-1"})),
            ("_caller_namespace", mock.MagicMock(return_value="ns-1")),
        ):
            p = mock.patch.object(chat, target, value)
            p.start()
            self.addCleanup(p.stop)

    def ask(self, question="How much leave?", reply='{"answer": "21 days.", "confidence": 0.9}'):
        with mock.patch.object(chat, "LLM_response", return_value={"response": reply, "usage": None, "model": "m"}):
            return self.client.post("/employee/question", params={"question": question, "session_id": "s1"})

    def stream(self, question="How much leave?", reply='{"answer": "21 days.", "confidence": 0.9}', fail=False):
        side = RuntimeError("provider down") if fail else None
        with mock.patch.object(LLM, "call_llm", return_value=FakeStream(reply), side_effect=side):
            return self.client.post("/employee/question/stream", params={"question": question, "session_id": "s1"})

    def events(self, res):
        return [json.loads(p[len("data: "):]) for p in res.text.split("\n\n") if p.startswith("data: ")]

    def used_up(self):
        self.reserve.side_effect = HTTPException(
            status_code=429, detail={"code": "daily_question_limit", "message": "used up", "limit": 30,
                                     "resets_at": "2026-12-25T00:00:00Z"}, headers={"Retry-After": "60"})

    def test_an_answer_counts_one_question_and_keeps_it(self):
        self.assertEqual(self.ask().status_code, 200)
        self.reserve.assert_called_once_with("company-1")
        self.reservation.release.assert_not_called()

        self.reserve.reset_mock()
        self.assertEqual(self.events(self.stream())[-1]["type"], "done")
        self.reserve.assert_called_once_with("company-1")
        self.reservation.release.assert_not_called()

    def test_used_up_limit_is_a_429_on_both_routes(self):
        self.used_up()
        res = self.ask()
        self.assertEqual(res.status_code, 429)
        self.assertEqual(res.json()["detail"]["code"], "daily_question_limit")
        self.assertEqual(res.headers["Retry-After"], "60")

        res = self.stream()
        self.assertEqual(res.status_code, 429, "refused before the stream starts, not inside a 200")
        self.assertEqual(res.json()["detail"]["code"], "daily_question_limit")

    def test_greetings_and_no_document_replies_are_free(self):
        self.used_up()
        self.assertEqual(self.ask(question="hello").status_code, 200)
        self.reserve.assert_not_called()
        self.assertEqual(self.events(self.stream(question="thanks"))[-1]["type"], "done")
        self.docs = []
        self.assertEqual(self.ask().status_code, 200)
        self.assertEqual(self.events(self.stream())[-1]["type"], "done")

    def test_a_failed_answer_gives_the_question_back(self):
        self.assertEqual(self.ask(reply="not json at all").status_code, 502)
        self.reservation.release.assert_called_once()

        self.reservation.reset_mock()
        self.assertEqual(self.events(self.stream(fail=True))[-1]["type"], "error")
        self.reservation.release.assert_called_once()


class UsageEndpointTests(unittest.TestCase):
    def setUp(self):
        admin = SimpleNamespace(id="admin-a")
        self.client = app_with(plan_route.plan_route, {user_auth.require_admin: lambda: admin})
        self.crud = mock.MagicMock()
        self.crud.get_company_plan_key.return_value = "pro"
        self.crud.member_usage.return_value = (12, 3)
        self.crud.questions_used.return_value = 41
        self.count = mock.MagicMock(return_value=2_500)
        for target, value in (
            ("plan_crud", self.crud),
            ("get_user_by_id", mock.MagicMock(return_value={"user_id": "admin-a", "company_id": "company-a"})),
            ("get_namespace_by_company_id", mock.MagicMock(return_value={"success": True, "namespace": "acme"})),
            ("namespace_vector_count", self.count),
            ("is_company_owner", mock.MagicMock(return_value=True)),
        ):
            p = mock.patch.object(plan_route, target, value)
            p.start()
            self.addCleanup(p.stop)

    def test_reports_the_plan_and_each_meter(self):
        res = self.client.get("/company/usage")
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual((body["plan"], body["plan_name"], body["is_owner"]), ("pro", "Pro", True))
        self.assertEqual(body["questions"]["used"], 41)
        self.assertEqual(body["questions"]["limit"], 500)
        self.assertTrue(body["questions"]["resets_at"].endswith("T00:00:00Z"))
        self.assertEqual(body["storage"], {"used": 2_500, "limit": 10_000})
        self.assertEqual(body["members"], {"used": 12, "pending_invitations": 3, "limit": 100})
        self.assertEqual([p["key"] for p in body["plans"]], ["free", "pro", "max"])
        self.crud.questions_used.assert_called_once_with("company-a", usage_limits.today_utc())
        self.count.assert_called_once_with("acme")

    def test_storage_is_null_when_pinecone_is_unreachable(self):
        self.count.side_effect = RuntimeError("pinecone down")
        with self.assertLogs("app.routes.plan_route", "ERROR"):
            body = self.client.get("/company/usage").json()
        self.assertEqual(body["storage"], {"used": None, "limit": 10_000})

    def test_unlimited_members_are_null(self):
        self.crud.get_company_plan_key.return_value = "max"
        self.assertIsNone(self.client.get("/company/usage").json()["members"]["limit"])

    def test_only_admins(self):
        client = app_with(plan_route.plan_route, {user_auth.get_current_user: lambda: SimpleNamespace(id="hr-1")})
        with mock.patch.object(user_auth, "get_user_role", return_value="hr"):
            self.assertEqual(client.get("/company/usage").status_code, 403)


class DocumentListEndpointTests(unittest.TestCase):
    def setUp(self):
        self.client = app_with(uploads.admin_router, {user_auth.require_hr_admin: lambda: SimpleNamespace(id="admin-a")})
        self.listing = mock.MagicMock(return_value=[{"document_id": "d1", "filename": "Leave.pdf"}])
        for target, value in (
            ("get_user_by_id", mock.MagicMock(return_value={"user_id": "admin-a", "company_id": "company-a"})),
            ("list_company_documents", self.listing),
        ):
            p = mock.patch.object(uploads, target, value)
            p.start()
            self.addCleanup(p.stop)

    def test_lists_the_callers_company_only(self):
        res = self.client.get("/documents")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"documents": [{"document_id": "d1", "filename": "Leave.pdf"}]})
        self.listing.assert_called_once_with("company-a")

    def test_storage_limit_refusal_has_a_code(self):
        err = usage_limits.storage_limit_error()
        self.assertEqual((err.status_code, err.detail["code"]), (413, "storage_limit"))


class SetPlanScriptTests(unittest.TestCase):
    def run_script(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = set_plan.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_changes_a_plan(self):
        changed = {"company_id": "c1", "company_name": "Acme", "namespace": "acme", "old_plan": "free", "plan": "pro"}
        with mock.patch.object(set_plan, "set_company_plan", return_value=changed) as setter:
            code, out, _ = self.run_script("ACME", "pro")
        self.assertEqual(code, 0)
        setter.assert_called_once_with("ACME", "pro")
        self.assertIn("free -> pro", out)

    def test_unknown_company_fails(self):
        with mock.patch.object(set_plan, "set_company_plan", return_value=None):
            code, _, err = self.run_script("nobody", "max")
        self.assertEqual(code, 1)
        self.assertIn("--list", err)

    def test_unknown_plan_is_rejected_before_touching_the_database(self):
        with mock.patch.object(set_plan, "set_company_plan") as setter, self.assertRaises(SystemExit):
            self.run_script("acme", "enterprise")
        setter.assert_not_called()

    def test_lists_companies(self):
        rows = [{"company_id": "c1", "company_name": "Acme", "namespace": "acme", "plan": "pro"}]
        with mock.patch.object(set_plan, "list_company_plans", return_value=rows):
            code, out, _ = self.run_script("--list")
        self.assertEqual(code, 0)
        self.assertIn("Acme", out)


if __name__ == "__main__":
    unittest.main()
