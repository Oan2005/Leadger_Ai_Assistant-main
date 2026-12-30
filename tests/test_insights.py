"""Phase 1 without a database: plan features, the CSV writer, and the missing-policy, export, plan
and analytics routes with their queries mocked. The SQL is tested in tests/test_insights_db.py."""
import csv
import io
import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import exports, plans, usage_limits  # noqa: E402
from app.auth import user_auth  # noqa: E402
from app.routes import analysis_metrics_route, exports_route, plan_route, policy_gaps_route  # noqa: E402

PROFILE = {"user_id": "user-a", "company_id": "company-a"}


def client_for(*routers, role="admin") -> TestClient:
    app = FastAPI()
    for router in routers:
        app.include_router(router)
    app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id="user-a")
    p = mock.patch.object(user_auth, "get_user_role", return_value=role)
    p.start()
    return TestClient(app), p


def parse_csv(body: bytes) -> list[list[str]]:
    assert body.startswith("\ufeff".encode()), "Excel needs the byte-order mark to read UTF-8"
    return list(csv.reader(io.StringIO(body.decode("utf-8-sig"), newline="")))


class PlanFeatureTests(unittest.TestCase):
    def test_free_has_no_extras_and_paid_plans_have_both(self):
        self.assertEqual(plans.PLANS["free"].features, frozenset())
        for key in ("pro", "max"):
            self.assertTrue(plans.PLANS[key].has(plans.POLICY_GAPS))
            self.assertTrue(plans.PLANS[key].has(plans.EXPORTS))

    def test_catalogue_lists_features_in_a_stable_order(self):
        catalogue = {p["key"]: p for p in plans.plan_catalogue()}
        self.assertEqual(catalogue["free"]["features"], [])
        self.assertEqual(catalogue["pro"]["features"], ["policy_gaps", "exports", "weekly_report", "review_reminders", "approved_answers"])


class EnsureFeatureTests(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(usage_limits, "_ENABLED", True), mock.patch.object(usage_limits, "plan_crud")):
            self.crud = p.start()
            self.addCleanup(p.stop)

    def test_refused_on_plans_without_it(self):
        self.crud.get_company_plan_key.return_value = "free"
        with self.assertRaises(HTTPException) as caught:
            usage_limits.ensure_feature("company-a", plans.EXPORTS)
        err = caught.exception
        self.assertEqual(err.status_code, 403)
        self.assertEqual((err.detail["code"], err.detail["feature"], err.detail["plan"]), ("plan_feature", "exports", "free"))

    def test_allowed_on_plans_with_it(self):
        self.crud.get_company_plan_key.return_value = "pro"
        usage_limits.ensure_feature("company-a", plans.EXPORTS)

    def test_a_database_error_allows_it(self):
        self.crud.get_company_plan_key.side_effect = RuntimeError("db down")
        with self.assertLogs("app.usage_limits", "ERROR"):
            usage_limits.ensure_feature("company-a", plans.POLICY_GAPS)


class CsvTests(unittest.TestCase):
    def test_header_rows_and_excel_friendly_encoding(self):
        body = exports.csv_bytes(["Question", "Resolved", "Confidence", "Asked at (UTC)", "Note"], [
            ("كم يوم إجازة؟", True, 0.8234, datetime(2026, 12, 24, 17, 30, tzinfo=timezone(timedelta(hours=3))), None),
            ("Line one\nline two, with a comma", False, None, date(2026, 12, 1), "x"),
        ])
        self.assertIn(b"\r\n", body)
        rows = parse_csv(body)
        self.assertEqual(rows[0], ["Question", "Resolved", "Confidence", "Asked at (UTC)", "Note"])
        self.assertEqual(rows[1], ["كم يوم إجازة؟", "Yes", "0.82", "2026-12-24 14:30", ""])
        self.assertEqual(rows[2], ["Line one\nline two, with a comma", "No", "", "2026-12-01", "x"])

    def test_text_that_looks_like_a_formula_is_made_inert(self):
        for text in ("=HYPERLINK(\"http://evil\")", "+1+1", "-2+3", "@SUM(A1)", "\tx", "\rx"):
            with self.subTest(text=text):
                self.assertEqual(exports.cell(text), "'" + text)
        self.assertEqual(exports.cell("Plain question"), "Plain question")
        self.assertEqual(exports.cell(-0.5), "-0.50")  # numbers stay numbers

    def test_download_headers(self):
        res = exports.csv_response("questions", ["A"], [], today=date(2026, 12, 24))
        self.assertEqual(res.headers["content-disposition"], 'attachment; filename="leadger-questions-2026-12-24.csv"')
        self.assertEqual(res.headers["cache-control"], "no-store")
        self.assertTrue(res.media_type.startswith("text/csv"))


class RouteTestCase(unittest.TestCase):
    """Routes with the caller's profile and plan mocked; the plan check itself is on."""

    routers: tuple = ()
    role = "admin"
    plan = "pro"

    def setUp(self):
        self.client, role_patch = client_for(*self.routers, role=self.role)
        self.addCleanup(role_patch.stop)
        self.plan_crud = mock.MagicMock()
        self.plan_crud.get_company_plan_key.side_effect = lambda _company: self.plan
        for target, name, value in (
            (usage_limits, "_ENABLED", True),
            (usage_limits, "plan_crud", self.plan_crud),
            (policy_gaps_route, "get_user_by_id", mock.MagicMock(return_value=PROFILE)),
        ):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def assertSince(self, since, days):
        expected = datetime.now(timezone.utc) - timedelta(days=days)
        self.assertLess(abs((since - expected).total_seconds()), 60)


class PolicyGapRouteTests(RouteTestCase):
    routers = (policy_gaps_route.policy_gaps_route,)
    role = "hr"

    def setUp(self):
        super().setUp()
        self.crud = mock.MagicMock()
        self.crud.policy_gaps.return_value = {"gaps": [{"topic": "remote_work", "questions": 3}], "handled": []}
        self.crud.mark_handled.return_value = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        p = mock.patch.object(policy_gaps_route, "policy_gaps_crud", self.crud)
        p.start()
        self.addCleanup(p.stop)

    def test_lists_gaps_for_a_period_or_all_time(self):
        res = self.client.get("/analysis/policy-gaps", params={"days": 30})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json(), {"days": 30, "gaps": [{"topic": "remote_work", "questions": 3}], "handled": []})
        company, since = self.crud.policy_gaps.call_args.args
        self.assertEqual(company, "company-a")
        self.assertSince(since, 30)

        self.assertEqual(self.client.get("/analysis/policy-gaps").json()["days"], None)
        self.assertIsNone(self.crud.policy_gaps.call_args.args[1])
        self.assertEqual(self.client.get("/analysis/policy-gaps", params={"days": 0}).status_code, 422)

    def test_mark_handled_and_reopen(self):
        res = self.client.post("/analysis/policy-gaps/remote_work/handled")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["topic"], "remote_work")
        self.crud.mark_handled.assert_called_once_with("company-a", "remote_work", "user-a")

        self.crud.reopen.return_value = True
        self.assertEqual(self.client.delete("/analysis/policy-gaps/remote_work/handled").json(), {"topic": "remote_work", "reopened": True})
        self.crud.reopen.return_value = False
        self.assertEqual(self.client.delete("/analysis/policy-gaps/remote_work/handled").status_code, 404)

    def test_rejects_made_up_topics(self):
        for topic in ("<script>", "x" * 65, "%20"):
            with self.subTest(topic=topic):
                self.assertIn(self.client.post(f"/analysis/policy-gaps/{topic}/handled").status_code, (404, 422))
        self.crud.mark_handled.assert_not_called()

    def test_free_plan_is_refused_with_a_code(self):
        self.plan = "free"
        for res in (self.client.get("/analysis/policy-gaps"), self.client.post("/analysis/policy-gaps/remote_work/handled")):
            self.assertEqual(res.status_code, 403)
            self.assertEqual(res.json()["detail"]["code"], "plan_feature")
        self.crud.policy_gaps.assert_not_called()
        self.crud.mark_handled.assert_not_called()

    def test_employees_are_refused(self):
        client, role_patch = client_for(policy_gaps_route.policy_gaps_route, role="employee")
        self.addCleanup(role_patch.stop)
        self.assertEqual(client.get("/analysis/policy-gaps").status_code, 403)


class ExportRouteTests(RouteTestCase):
    routers = (exports_route.exports_route,)

    def setUp(self):
        super().setUp()
        self.crud = mock.MagicMock()
        asked = datetime(2026, 12, 24, 9, 15, tzinfo=timezone.utc)
        self.crud.questions.return_value = [(asked, "Erin", "employee", "=1+1", "No.", 0.3, "remote_work", "HR",
                                             "neutral", False, True, True, False)]
        self.crud.hr_requests.return_value = [(asked, "Erin", "erin@x.test", "Visa?", "open", None, None, None)]
        self.crud.people.return_value = [("Erin", "erin@x.test", "+100", "employee", asked)]
        self.gaps = mock.MagicMock()
        self.gaps.policy_gaps.return_value = {"gaps": [{
            "topic": "remote_work", "questions": 2, "people": 2, "first_asked": asked, "last_asked": asked,
            "samples": [{"question": "Abroad?"}, {"question": "Spain?"}]}], "handled": []}
        for name, value in (("exports_crud", self.crud), ("policy_gaps_crud", self.gaps)):
            p = mock.patch.object(exports_route, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_questions_csv(self):
        res = self.client.get("/exports/questions.csv", params={"filter": "flagged", "days": 7})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertIn("leadger-flagged-questions-", res.headers["content-disposition"])
        rows = parse_csv(res.content)
        self.assertEqual(rows[0], exports_route.QUESTION_HEADER)
        self.assertEqual(rows[1][:4], ["2026-12-24 09:15", "Erin", "employee", "'=1+1"])
        company, since, which = self.crud.questions.call_args.args
        self.assertEqual((company, which), ("company-a", "flagged"))
        self.assertSince(since, 7)
        self.assertEqual(self.client.get("/exports/questions.csv", params={"filter": "everything"}).status_code, 422)

    def test_other_exports(self):
        gaps = parse_csv(self.client.get("/exports/policy-gaps.csv").content)
        self.assertEqual(gaps[0], exports_route.POLICY_GAP_HEADER)
        self.assertEqual(gaps[1][0:3], ["remote_work", "2", "2"])
        self.assertEqual(gaps[1][5], "Abroad?\nSpain?")
        self.assertEqual(parse_csv(self.client.get("/exports/hr-requests.csv").content)[1][3], "Visa?")
        self.assertEqual(parse_csv(self.client.get("/exports/people.csv").content)[1][0], "Erin")

    def test_free_plan_is_refused(self):
        self.plan = "free"
        res = self.client.get("/exports/questions.csv")
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"]["feature"], "exports")
        self.crud.questions.assert_not_called()

    def test_people_export_is_for_admins_only(self):
        client, role_patch = client_for(exports_route.exports_route, role="hr")
        self.addCleanup(role_patch.stop)
        self.assertEqual(client.get("/exports/people.csv").status_code, 403)
        self.assertEqual(client.get("/exports/questions.csv").status_code, 200)


class CompanyPlanRouteTests(RouteTestCase):
    routers = (plan_route.plan_route,)
    role = "hr"

    def setUp(self):
        super().setUp()
        for name, value in (("plan_crud", self.plan_crud), ("get_user_by_id", mock.MagicMock(return_value=PROFILE))):
            p = mock.patch.object(plan_route, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_hr_can_see_what_the_plan_includes(self):
        self.assertEqual(self.client.get("/company/plan").json(),
                         {"plan": "pro", "plan_name": "Pro", "features": ["policy_gaps", "exports", "weekly_report", "review_reminders", "approved_answers"]})
        self.plan = "free"
        self.assertEqual(self.client.get("/company/plan").json()["features"], [])


class AnalyticsPeriodRouteTests(RouteTestCase):
    routers = (analysis_metrics_route.analysis_chat_route,)

    def test_days_becomes_a_start_time(self):
        analytics = mock.MagicMock(return_value={"overview": {}})
        with mock.patch.object(analysis_metrics_route, "get_company_analytics", analytics), \
                mock.patch.object(analysis_metrics_route, "get_user_by_id", return_value=PROFILE):
            self.assertEqual(self.client.get("/analysis", params={"days": 90}).status_code, 200)
            self.assertSince(analytics.call_args.args[1], 90)
            self.client.get("/analysis")
            self.assertEqual(analytics.call_args.args, ("company-a", None))


class RecentQuestionsRouteTests(unittest.TestCase):
    def ask(self, role, query=""):
        client, p = client_for(analysis_metrics_route.analysis_chat_route, role=role)
        self.addCleanup(p.stop)
        with mock.patch.object(analysis_metrics_route, "caller_profile", return_value=PROFILE), \
                mock.patch.object(analysis_metrics_route, "recent_questions", return_value=[{"question": "q"}]) as recent:
            return client.get("/analysis/questions" + query), recent

    def test_hr_reads_one_category_of_their_own_company(self):
        res, recent = self.ask("hr", "?topic=insurance")
        self.assertEqual(res.json(), {"questions": [{"question": "q"}]})
        recent.assert_called_once_with("company-a", "insurance")

    def test_employees_are_refused(self):
        res, recent = self.ask("employee")
        self.assertEqual(res.status_code, 403)
        recent.assert_not_called()


if __name__ == "__main__":
    unittest.main()
