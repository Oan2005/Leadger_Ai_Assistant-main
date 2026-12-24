"""Phase 2 without a database: when scheduled emails are due, their wording and rendering, the
runner's claim/send/retry logic, and the settings, schedule, preview and review-date routes. The
SQL is tested in tests/test_notifications_db.py."""
import unittest
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import plans, usage_limits  # noqa: E402
from app.auth import user_auth  # noqa: E402
from app.database.crud import notifications_crud, plan_crud  # noqa: E402
from app.notifications import emails, runner, schedule, texts  # noqa: E402
from app.notifications.report import WeeklyReport  # noqa: E402
from app.routes import document_review_route, notifications_route  # noqa: E402

RIYADH = ZoneInfo("Asia/Riyadh")    # UTC+3 all year
LONDON = ZoneInfo("Europe/London")  # GMT, then BST from 29 March 2026
BASE_URL = "https://app.example.com"


def utc(*args) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


def report(**overrides) -> WeeklyReport:
    values = dict(
        company_name="Cedarline", first_day=date(2026, 12, 14), last_day=date(2026, 12, 20), today=date(2026, 12, 21),
        questions=42, previous_questions=40, people=9, unresolved=3, hr_review=4,
        topics=[{"topic": "annual_leave", "questions": 12}, {"topic": "other", "questions": 5}],
        gaps=[{"topic": "remote_work", "questions": 6, "example": "Can I work from Spain?"}], gap_topics=2,
        open_requests=2, oldest_open_request=utc(2026, 12, 17, 10),
        documents=[{"filename": "Leave policy.pdf", "review_by": date(2026, 12, 1)},
                   {"filename": "Travel.docx", "review_by": date(2027, 1, 10)}],
    )
    values.update(overrides)
    return WeeklyReport(**values)


ADMIN = {"user_id": "u1", "email": "admin@example.com", "full_name": "Ada", "role": "admin", "language": "en"}
HR = {"user_id": "u2", "email": "hr@example.com", "full_name": "Hal", "role": "hr", "language": "ar"}


# -- schedule -------------------------------------------------------------------------------------

class ScheduleTests(unittest.TestCase):
    # 2026-12-21 is a Monday; 08:00 in Riyadh is 05:00 UTC.
    def test_weekly_report_is_due_from_eight_local_time_for_48_hours(self):
        self.assertIsNone(schedule.weekly_report_due(utc(2026, 12, 21, 4, 59), RIYADH, 1))
        self.assertEqual(schedule.weekly_report_due(utc(2026, 12, 21, 5, 0), RIYADH, 1), date(2026, 12, 21))
        self.assertEqual(schedule.weekly_report_due(utc(2026, 12, 23, 4, 59), RIYADH, 1), date(2026, 12, 21))
        self.assertIsNone(schedule.weekly_report_due(utc(2026, 12, 23, 5, 0), RIYADH, 1))

    def test_report_day_is_any_iso_weekday(self):
        # Sunday 2026-12-20, 08:00 Riyadh.
        self.assertEqual(schedule.weekly_report_due(utc(2026, 12, 20, 5), RIYADH, 7), date(2026, 12, 20))
        self.assertIsNone(schedule.weekly_report_due(utc(2026, 12, 20, 5), RIYADH, 1))

    def test_eight_oclock_follows_daylight_saving(self):
        # Monday 30 March 2026 is in BST: 08:00 London is 07:00 UTC (a week earlier it was 08:00 UTC).
        self.assertIsNone(schedule.weekly_report_due(utc(2026, 3, 30, 6, 59), LONDON, 1))
        self.assertEqual(schedule.weekly_report_due(utc(2026, 3, 30, 7, 0), LONDON, 1), date(2026, 3, 30))
        self.assertEqual(schedule.last_weekly_send(utc(2026, 3, 29, 12), LONDON, 1), datetime(2026, 3, 23, 8, tzinfo=LONDON))

    def test_next_send(self):
        nxt = schedule.next_weekly_send(utc(2026, 12, 24, 12), RIYADH, 1)
        self.assertEqual(nxt.astimezone(timezone.utc), utc(2026, 12, 28, 5))

    def test_report_covers_the_seven_local_days_before_the_send_day(self):
        start, end = schedule.report_period(date(2026, 12, 21), RIYADH)
        self.assertEqual((start.astimezone(timezone.utc), end.astimezone(timezone.utc)),
                         (utc(2026, 12, 13, 21), utc(2026, 12, 20, 21)))

    def test_reminder_day_turns_over_at_eight(self):
        self.assertEqual(schedule.reminder_day(utc(2026, 12, 21, 4, 59), RIYADH), date(2026, 12, 20))
        self.assertEqual(schedule.reminder_day(utc(2026, 12, 21, 5, 0), RIYADH), date(2026, 12, 21))

    def test_time_zones(self):
        self.assertEqual(schedule.zone(None), timezone.utc)
        self.assertEqual(schedule.zone("Not/AZone"), timezone.utc)
        self.assertEqual(schedule.zone("Asia/Riyadh"), RIYADH)
        self.assertTrue(schedule.is_known_timezone("Asia/Riyadh"))
        self.assertTrue(schedule.is_known_timezone("UTC"))
        self.assertFalse(schedule.is_known_timezone("Mars/Base"))

    def test_add_months_clamps_to_the_months_end(self):
        self.assertEqual(schedule.add_months(date(2027, 1, 31), 1), date(2027, 2, 28))
        self.assertEqual(schedule.add_months(date(2026, 11, 30), 3), date(2027, 2, 28))
        self.assertEqual(schedule.add_months(date(2026, 12, 24), 12), date(2027, 12, 24))
        self.assertEqual(schedule.add_months(date(2028, 2, 29), 12), date(2029, 2, 28))


class NoticeStageTests(unittest.TestCase):
    today = date(2026, 12, 21)

    def stage(self, days_away, sent=None):
        return notifications_crud.notice_stage(self.today + timedelta(days=days_away), sent, self.today)

    def test_each_reminder_once(self):
        self.assertIsNone(self.stage(31))
        self.assertEqual(self.stage(30), "due_soon")
        self.assertIsNone(self.stage(30, sent="due_soon"))
        self.assertEqual(self.stage(0), "overdue")
        self.assertEqual(self.stage(0, sent="due_soon"), "overdue")
        self.assertEqual(self.stage(-200), "overdue")
        self.assertIsNone(self.stage(-1, sent="overdue"))


# -- wording ----------------------------------------------------------------------------------------

class TextTests(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(texts.day(date(2026, 12, 5), "en"), "Dec 5")
        self.assertEqual(texts.day(date(2026, 12, 5), "en", year=True), "Dec 5, 2026")
        self.assertEqual(texts.day(date(2026, 12, 5), "ar", year=True), "5 ديسمبر 2026")
        self.assertEqual(texts.period(date(2026, 12, 14), date(2026, 12, 20), "en"), "Dec 14 – Dec 20, 2026")

    def test_topics_match_the_app(self):
        self.assertEqual(texts.topic("annual_leave", "en"), "Annual leave")
        self.assertEqual(texts.topic("annual_leave", "ar"), "الإجازة السنوية")
        self.assertEqual(texts.topic("other", "en"), "Other topics")
        self.assertEqual(texts.topic("new_topic", "ar"), "New topic")  # unknown: humanized

    def test_unknown_language_falls_back_to_english(self):
        self.assertEqual(texts.text("weekly.title", "fr"), "Weekly report")
        self.assertEqual(texts.plural("gaps.count", 1, "en"), "1 unanswered question")
        self.assertEqual(texts.plural("gaps.count", 4, "en"), "4 unanswered questions")


class WeeklyEmailTests(unittest.TestCase):
    def test_english_report(self):
        email = emails.render_weekly_report(report(), ADMIN, BASE_URL)
        self.assertEqual(email.subject, "Weekly HR report · Cedarline · Dec 14 – Dec 20, 2026")
        for expected in ('dir="ltr"', "Questions asked", "up 5% on last week", "Annual leave", "Other topics",
                         "Remote work", "Can I work from Spain?", "2 requests are waiting for a reply, the oldest since Dec 17.",
                         "Leave policy.pdf", "review was due Dec 1, 2026", "review by Jan 10, 2027",
                         f'href="{BASE_URL}/policy-gaps"', f'href="{BASE_URL}/profile#notifications"'):
            self.assertIn(expected, email.html)
        self.assertIn(f"Open Leadger: {BASE_URL}/overview", email.text)
        self.assertIn("you’re an administrator at \u2068Cedarline\u2069", email.text)

    def test_arabic_report_is_right_to_left(self):
        email = emails.render_weekly_report(report(), {**ADMIN, "language": "ar"}, BASE_URL)
        # The Latin company name goes last, so it can't pull the date's "14" into it.
        self.assertEqual(email.subject, "التقرير الأسبوعي للموارد البشرية · 14 ديسمبر – 20 ديسمبر 2026 · Cedarline")
        # In the body, names and questions are isolated (U+2068 ... U+2069) for the same reason.
        self.assertIn("\u2068Cedarline\u2069 · 14 ديسمبر", email.html)
        self.assertIn("«\u2068Can I work from Spain?\u2069»", email.html)
        for expected in ('lang="ar" dir="rtl"', "الإجازة السنوية", "14 ديسمبر – 20 ديسمبر 2026", "طلبات تنتظر الرد: 2"):
            self.assertIn(expected, email.html)

    def test_documents_only_go_to_admins(self):
        self.assertNotIn("Leave policy.pdf", emails.render_weekly_report(report(), {**HR, "language": "en"}, BASE_URL).html)
        self.assertTrue(report().has_news_for("hr"))
        quiet = report(questions=0, open_requests=0)
        self.assertTrue(quiet.has_news_for("admin"))
        self.assertFalse(quiet.has_news_for("hr"))

    def test_quiet_week(self):
        html = emails.render_weekly_report(report(questions=0, previous_questions=0, topics=[], gaps=[], gap_topics=0),
                                           ADMIN, BASE_URL).html
        self.assertIn("No one asked the assistant a question this week.", html)
        self.assertNotIn("Questions asked", html)

    def test_week_on_week_change(self):
        cases = {(10, 0): "none the week before", (10, 10): "same as last week", (8, 10): "down 20% on last week",
                 (15, 10): "up 50% on last week"}
        for (now, before), expected in cases.items():
            self.assertEqual(emails._change(now, before, "en"), expected)
        self.assertEqual(emails._change(0, 0, "en"), "")

    def test_names_and_questions_are_escaped(self):
        email = emails.render_weekly_report(
            report(company_name='<b>Evil</b> & "Co"',
                   gaps=[{"topic": "other", "questions": 1, "example": "<script>alert(1)</script>"}],
                   documents=[{"filename": "<img src=x onerror=alert(1)>.pdf", "review_by": date(2026, 12, 1)}]),
            ADMIN, BASE_URL)
        self.assertNotIn("<script>", email.html)
        self.assertNotIn("<img src=x", email.html)
        self.assertNotIn("<b>Evil</b>", email.html)
        self.assertIn("&lt;b&gt;Evil&lt;/b&gt; &amp; &quot;Co&quot;", email.html)


class ReviewEmailTests(unittest.TestCase):
    notices = [({"filename": "Leave.pdf", "review_by": date(2026, 12, 1)}, "overdue"),
               ({"filename": "Travel.docx", "review_by": date(2027, 1, 10)}, "due_soon")]

    def test_groups_by_stage(self):
        email = emails.render_review_reminder("Cedarline", self.notices, ADMIN, BASE_URL, 30)
        self.assertEqual(email.subject, "Review reminder: 2 documents · Cedarline")
        self.assertLess(email.html.index("Review date reached"), email.html.index("Leave.pdf"))
        self.assertLess(email.html.index("Coming up"), email.html.index("Travel.docx"))
        self.assertIn(f"Review documents: {BASE_URL}/documents", email.text)
        one = emails.render_review_reminder("Cedarline", self.notices[:1], {**ADMIN, "language": "ar"}, BASE_URL, 30)
        self.assertEqual(one.subject, "تذكير بمراجعة مستند · Cedarline")
        self.assertNotIn("قريبًا</h2>", one.html)

    def test_message(self):
        msg = emails.build_message("a@example.com", emails.render_review_reminder("C", self.notices, ADMIN, BASE_URL, 30),
                                   "noreply@example.com")
        self.assertIsInstance(msg, EmailMessage)
        self.assertEqual((msg["To"], msg["From"], msg["Auto-Submitted"]),
                         ("a@example.com", "Leadger <noreply@example.com>", "auto-generated"))
        self.assertEqual([p.get_content_type() for p in msg.iter_parts()], ["text/plain", "text/html"])
        self.assertEqual(emails.build_message("a@example.com", emails.Email("s", "<p></p>", "t"), None)["From"], "Leadger <>")


# -- runner -----------------------------------------------------------------------------------------

class RunnerTestCase(unittest.TestCase):
    company = {"company_id": "c1", "company_name": "Cedarline", "plan": "pro", "report_day": 1, "timezone": "Asia/Riyadh"}
    monday_8am = utc(2026, 12, 21, 5)  # 08:00 Riyadh

    def setUp(self):
        self.crud = {
            "companies_on_plans": mock.MagicMock(return_value=[self.company]),
            "claim": mock.MagicMock(return_value=True),
            "finish": mock.MagicMock(),
            "recipients": mock.MagicMock(side_effect=lambda cid, kind: [ADMIN, HR] if kind == "weekly_report" else [ADMIN]),
            "documents_for_review": mock.MagicMock(return_value=[]),
            "record_notices": mock.MagicMock(),
        }
        for name, value in self.crud.items():
            self.patch(notifications_crud, name, value)
        self.deliver = self.patch(runner, "deliver_email", mock.MagicMock(return_value=None))
        self.patch(runner, "_smtp_config_problem", mock.MagicMock(return_value=None))
        self.build = self.patch(runner, "build_weekly_report", mock.MagicMock(return_value=report()))

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)
        return value

    def sent_to(self):
        return [c.args[1] for c in self.deliver.call_args_list]


class WeeklyRunnerTests(RunnerTestCase):
    def test_sends_once_to_each_recipient_when_due(self):
        self.assertEqual(runner.run_due(self.monday_8am), {"c1": {"weekly_report": "sent"}})
        self.crud["companies_on_plans"].assert_called_once_with(["pro", "max"])
        self.crud["claim"].assert_called_once_with("c1", "weekly_report", date(2026, 12, 21))
        self.assertEqual(self.sent_to(), ["admin@example.com", "hr@example.com"])
        self.crud["finish"].assert_called_once_with("c1", "weekly_report", date(2026, 12, 21), "sent", 2, "")
        self.assertEqual(self.build.call_args.args[1], date(2026, 12, 21))

    def test_nothing_between_report_times(self):
        self.assertEqual(runner.run_due(utc(2026, 12, 24, 12)), {})
        self.crud["claim"].assert_not_called()

    def test_already_claimed_is_not_sent_again(self):
        self.crud["claim"].return_value = False
        self.assertEqual(runner.run_due(self.monday_8am), {})
        self.deliver.assert_not_called()

    def test_all_failures_mark_it_failed_for_a_retry(self):
        self.deliver.return_value = "The email server couldn't be reached."
        self.assertEqual(runner.run_due(self.monday_8am)["c1"]["weekly_report"], "failed")
        status, sent, error = self.crud["finish"].call_args.args[3:]
        self.assertEqual((status, sent), ("failed", 0))
        self.assertIn("admin@example.com: The email server couldn't be reached.", error)

    def test_one_success_counts_as_sent(self):
        self.deliver.side_effect = [None, "refused"]
        self.assertEqual(runner.run_due(self.monday_8am)["c1"]["weekly_report"], "sent")
        self.assertEqual(self.crud["finish"].call_args.args[3:5], ("sent", 1))

    def test_skips_people_with_nothing_to_hear(self):
        self.build.return_value = report(questions=0, open_requests=0)  # only documents: admins
        runner.run_due(self.monday_8am)
        self.assertEqual(self.sent_to(), ["admin@example.com"])
        self.build.return_value = report(questions=0, open_requests=0, documents=[])
        self.deliver.reset_mock()
        self.assertEqual(runner.run_due(self.monday_8am)["c1"]["weekly_report"], "skipped")
        self.deliver.assert_not_called()

    def test_an_error_is_recorded_and_does_not_stop_other_companies(self):
        other = {**self.company, "company_id": "c2"}
        self.crud["companies_on_plans"].return_value = [self.company, other]
        self.build.side_effect = [RuntimeError("database went away"), report()]
        with self.assertLogs(runner.logger, "ERROR"):
            results = runner.run_due(self.monday_8am)
        self.assertEqual(results, {"c1": {"weekly_report": "failed"}, "c2": {"weekly_report": "sent"}})
        first_finish = self.crud["finish"].call_args_list[0]
        self.assertEqual(first_finish.args[3], "failed")
        self.assertIn("database went away", first_finish.kwargs["error"])

    def test_no_email_setup_means_no_pass(self):
        runner._smtp_config_problem.return_value = "SMTP_USER and SMTP_PASSWORD are not set"
        self.patch(runner, "_warned_unconfigured", False)
        with self.assertLogs(runner.logger, "WARNING") as logs:
            self.assertEqual(runner.run_due(self.monday_8am), {})
            self.assertEqual(runner.run_due(self.monday_8am), {})
        self.assertEqual(len(logs.records), 1)  # said once, not on every pass
        self.crud["companies_on_plans"].assert_not_called()


class ReviewRunnerTests(RunnerTestCase):
    def setUp(self):
        super().setUp()
        self.today = date(2026, 12, 24)
        self.docs = [{"document_id": "d1", "filename": "Leave.pdf", "review_by": self.today, "review_notice": "due_soon"},
                     {"document_id": "d2", "filename": "Travel.docx", "review_by": self.today + timedelta(days=10), "review_notice": None},
                     {"document_id": "d3", "filename": "Done.pdf", "review_by": self.today + timedelta(days=5), "review_notice": "due_soon"}]
        self.crud["documents_for_review"].return_value = self.docs
        self.thursday = utc(2026, 12, 24, 6)  # no weekly report on Thursdays

    def test_sends_the_due_notices_once_and_records_them(self):
        self.assertEqual(runner.run_due(self.thursday), {"c1": {"review_reminders": "sent"}})
        self.crud["claim"].assert_called_once_with("c1", "review_reminder", self.today)
        self.assertEqual(self.sent_to(), ["admin@example.com"])
        self.crud["record_notices"].assert_called_once_with("c1", [(self.docs[0], "overdue"), (self.docs[1], "due_soon")])

    def test_nothing_due_claims_nothing(self):
        self.crud["documents_for_review"].return_value = [self.docs[2]]
        self.assertEqual(runner.run_due(self.thursday), {})
        self.crud["claim"].assert_not_called()

    def test_failed_sends_are_not_recorded(self):
        self.deliver.return_value = "refused"
        self.assertEqual(runner.run_due(self.thursday)["c1"]["review_reminders"], "failed")
        self.crud["record_notices"].assert_not_called()

    def test_with_nobody_to_tell_the_notices_are_dropped(self):
        self.crud["recipients"].side_effect = lambda cid, kind: []
        self.assertEqual(runner.run_due(self.thursday)["c1"]["review_reminders"], "skipped")
        self.deliver.assert_not_called()
        self.crud["record_notices"].assert_called_once()


class FreePlanRunnerTests(RunnerTestCase):
    def test_a_plan_without_the_feature_gets_nothing(self):
        self.crud["companies_on_plans"].return_value = [{**self.company, "plan": "free"}]
        self.assertEqual(runner.run_due(self.monday_8am), {})
        self.crud["claim"].assert_not_called()


# -- routes -----------------------------------------------------------------------------------------

PROFILE = {"user_id": "user-a", "company_id": "company-a", "email": "me@example.com", "full_name": "Me"}


class RouteTestCase(unittest.TestCase):
    routers = (notifications_route.notifications_route, document_review_route.document_review_route)

    def client(self, role="admin", plan="pro"):
        app = FastAPI()
        for router in self.routers:
            app.include_router(router)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id="user-a")
        profile = {**PROFILE, "role": role}
        for target, name, value in (
            (user_auth, "get_user_role", mock.MagicMock(return_value=role)),
            (notifications_route, "get_user_by_id", mock.MagicMock(return_value=profile)),
            (document_review_route, "get_user_by_id", mock.MagicMock(return_value=profile)),
            (plan_crud, "get_company_plan_key", mock.MagicMock(return_value=plan)),
            (usage_limits, "_ENABLED", True),
        ):
            self.patch(target, name, value)
        return TestClient(app)

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)
        return value


class SettingsRouteTests(RouteTestCase):
    def setUp(self):
        self.get = self.patch(notifications_crud, "get_user_settings", mock.MagicMock(return_value=dict(notifications_crud.DEFAULT_SETTINGS)))
        self.save = self.patch(notifications_crud, "save_user_settings",
                               mock.MagicMock(side_effect=lambda uid, changes: {**notifications_crud.DEFAULT_SETTINGS, **changes}))

    def test_what_each_person_can_get(self):
        cases = {("admin", "pro"): (True, True), ("hr", "pro"): (True, False), ("admin", "free"): (False, False)}
        for (role, plan), expected in cases.items():
            body = self.client(role, plan).get("/me/notifications").json()
            self.assertEqual((body["available"]["weekly_report"], body["available"]["review_reminders"]), expected)
            self.assertEqual(body["language"], "en")

    def test_changes_only_whats_given(self):
        res = self.client().put("/me/notifications", json={"language": "ar"})
        self.assertEqual((res.status_code, res.json()["language"]), (200, "ar"))
        self.save.assert_called_once_with("user-a", {"language": "ar"})
        self.assertEqual(self.client().put("/me/notifications", json={"language": "fr"}).status_code, 422)

    def test_employees_have_no_email_settings(self):
        self.assertEqual(self.client("employee").get("/me/notifications").status_code, 403)


class ScheduleRouteTests(RouteTestCase):
    company = {"company_id": "company-a", "company_name": "Cedarline", "plan": "pro", "report_day": 1, "timezone": None}

    def setUp(self):
        self.patch(notifications_crud, "get_company", mock.MagicMock(return_value=self.company))
        self.save = self.patch(notifications_crud, "save_report_schedule",
                               mock.MagicMock(side_effect=lambda cid, day, tz: {**self.company, "report_day": day, "timezone": tz}))

    def test_get(self):
        body = self.client().get("/company/report-schedule").json()
        self.assertEqual((body["report_day"], body["timezone"], body["send_hour"]), (1, None, 8))
        self.assertTrue(body["next_send_at"].endswith("T08:00:00Z"))

    def test_save(self):
        res = self.client().put("/company/report-schedule", json={"report_day": 7, "timezone": "Asia/Riyadh"})
        self.assertEqual(res.status_code, 200)
        self.save.assert_called_once_with("company-a", 7, "Asia/Riyadh")
        self.assertTrue(res.json()["next_send_at"].endswith("T05:00:00Z"))
        self.client().put("/company/report-schedule", json={"report_day": 2, "timezone": " "})
        self.assertEqual(self.save.call_args.args, ("company-a", 2, None))

    def test_refusals(self):
        client = self.client()
        self.assertEqual(client.put("/company/report-schedule", json={"report_day": 1, "timezone": "Mars/Base"}).json(),
                         {"detail": "Unknown time zone."})
        self.assertEqual(client.put("/company/report-schedule", json={"report_day": 8}).status_code, 422)
        self.assertEqual(self.client("hr").put("/company/report-schedule", json={"report_day": 1}).status_code, 403)
        locked = self.client(plan="free").get("/company/report-schedule")
        self.assertEqual((locked.status_code, locked.json()["detail"]["code"]), (403, "plan_feature"))
        self.save.assert_not_called()


class PreviewRouteTests(RouteTestCase):
    def setUp(self):
        self.patch(notifications_crud, "get_company", mock.MagicMock(return_value=ScheduleRouteTests.company))
        self.patch(notifications_crud, "get_user_settings", mock.MagicMock(return_value={**notifications_crud.DEFAULT_SETTINGS, "language": "ar"}))
        self.patch(notifications_route, "build_weekly_report", mock.MagicMock(return_value=report()))
        self.deliver = self.patch(notifications_route, "deliver_email", mock.MagicMock(return_value=None))

    def test_preview_in_the_persons_language_or_the_one_asked(self):
        body = self.client("hr").get("/notifications/weekly-report/preview").json()
        self.assertIn('dir="rtl"', body["html"])
        self.assertNotIn("Leave policy.pdf", body["html"])  # HR: no documents
        self.assertEqual((body["first_day"], body["last_day"]), ("2026-12-14", "2026-12-20"))
        english = self.client().get("/notifications/weekly-report/preview", params={"lang": "en"}).json()
        self.assertTrue(english["subject"].startswith("Weekly HR report"))
        self.assertIn("Leave policy.pdf", english["html"])

    def test_test_email(self):
        res = self.client().post("/notifications/weekly-report/test", json={"lang": "en"})
        self.assertEqual(res.json(), {"sent_to": "me@example.com"})
        self.assertEqual(self.deliver.call_args.args[1], "me@example.com")
        self.deliver.return_value = "The email couldn't be sent."
        res = self.client().post("/notifications/weekly-report/test")
        self.assertEqual((res.status_code, res.json()["detail"]), (502, "The email couldn't be sent."))

    def test_locked_on_free(self):
        self.assertEqual(self.client(plan="free").get("/notifications/weekly-report/preview").status_code, 403)
        self.assertEqual(self.client(plan="free").post("/notifications/weekly-report/test").status_code, 403)
        self.deliver.assert_not_called()


class ReviewRouteTests(RouteTestCase):
    doc = "6f0c1a52-8f7e-4d3b-9a51-1c2d3e4f5a6b"

    def row(self, review_by):
        return {"document_id": self.doc, "review_by": review_by, "reviewed_at": None, "reviewed_by": None}

    def setUp(self):
        self.set_date = self.patch(notifications_crud, "set_review_date",
                                   mock.MagicMock(side_effect=lambda cid, did, d: self.row(d)))
        self.reviewed = self.patch(notifications_crud, "mark_reviewed",
                                   mock.MagicMock(side_effect=lambda cid, did, uid, d: self.row(d)))

    def test_set_and_clear_the_date(self):
        client = self.client()
        res = client.put(f"/documents/{self.doc}/review-date", json={"review_by": "2027-06-30"})
        self.assertEqual((res.status_code, res.json()["review_by"]), (200, "2027-06-30"))
        self.set_date.assert_called_once_with("company-a", self.doc, date(2027, 6, 30))
        self.assertIsNone(client.put(f"/documents/{self.doc}/review-date", json={"review_by": None}).json()["review_by"])

    def test_mark_reviewed(self):
        today = datetime.now(timezone.utc).date()
        client = self.client()
        self.assertEqual(client.post(f"/documents/{self.doc}/reviewed").json()["review_by"],
                         schedule.add_months(today, 12).isoformat())
        self.assertEqual(client.post(f"/documents/{self.doc}/reviewed", json={"next_review_months": 6}).json()["review_by"],
                         schedule.add_months(today, 6).isoformat())
        self.assertIsNone(client.post(f"/documents/{self.doc}/reviewed", json={"next_review_months": None}).json()["review_by"])
        self.assertEqual(self.reviewed.call_args.args[:3], ("company-a", self.doc, "user-a"))

    def test_refusals(self):
        client = self.client()
        self.set_date.side_effect = lambda *a: None
        self.assertEqual(client.put(f"/documents/{self.doc}/review-date", json={"review_by": "2027-01-01"}).status_code, 404)
        self.assertEqual(client.put(f"/documents/{self.doc}/review-date", json={"review_by": "2099-01-01"}).status_code, 422)
        self.assertEqual(client.put("/documents/not-a-uuid/review-date", json={"review_by": None}).status_code, 422)
        self.assertEqual(client.post(f"/documents/{self.doc}/reviewed", json={"next_review_months": 0}).status_code, 422)
        self.assertEqual(self.client("hr").post(f"/documents/{self.doc}/reviewed").status_code, 403)
        self.assertEqual(self.client(plan="free").post(f"/documents/{self.doc}/reviewed").status_code, 403)


class PlanFeatureTests(unittest.TestCase):
    def test_pro_and_max_include_the_emails(self):
        for key in ("pro", "max"):
            self.assertTrue(plans.PLANS[key].has(plans.WEEKLY_REPORT))
            self.assertTrue(plans.PLANS[key].has(plans.REVIEW_REMINDERS))
        self.assertFalse(plans.PLANS["free"].has(plans.WEEKLY_REPORT))
        self.assertEqual(plans.plan_summary(plans.PLANS["pro"])["features"],
                         ["policy_gaps", "exports", "weekly_report", "review_reminders", "approved_answers"])


if __name__ == "__main__":
    unittest.main()
