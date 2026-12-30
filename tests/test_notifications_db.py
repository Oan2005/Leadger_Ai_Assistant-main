"""Phase 2 against a real PostgreSQL: migration 010, email settings, recipients, the claims that make
each email go out once, the weekly report's numbers, document review dates, and whole scheduler
passes with only the SMTP step faked.

    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \\
        python -m unittest tests.test_notifications_db -v

The suite refuses to run against anything but a local database, because it drops tables.
"""
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "app" / "database" / "migrations"
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

if not TEST_DATABASE_URL:
    raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable local PostgreSQL database to run these tests.")
if urlparse(TEST_DATABASE_URL).hostname not in ("localhost", "127.0.0.1", "::1"):
    raise RuntimeError("TEST_DATABASE_URL must point at a local database: this suite drops and recreates tables.")

from tests import support  # noqa: E402,F401  (must run before any `app` import)

import psycopg2  # noqa: E402

from app.database.crud import notifications_crud as crud, policy_gaps_crud  # noqa: E402
from app.notifications import runner  # noqa: E402

# The production tables these queries touch (introspected), as they are before migration 010.
SCHEMA = """
DROP TABLE IF EXISTS scheduled_emails, notification_settings, policy_gap_reviews, conversation_analysis,
    hr_requests, conversations, documents, users, companies CASCADE;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated; END IF;
END $$;
CREATE TABLE companies (
    company_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_name text NOT NULL,
    created_at timestamp DEFAULT now(), namespace text UNIQUE,
    plan text NOT NULL DEFAULT 'free' CHECK (plan IN ('free', 'pro', 'max')));
CREATE TABLE users (
    user_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_id uuid NOT NULL REFERENCES companies,
    full_name text, email text NOT NULL UNIQUE, role text NOT NULL, created_at timestamptz DEFAULT now(), phone text);
CREATE TABLE documents (
    document_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_id uuid REFERENCES companies,
    uploaded_by uuid REFERENCES users, filename text NOT NULL, version integer NOT NULL, status text NOT NULL,
    pinecone_namespace text NOT NULL, total_chunks integer NOT NULL, uploaded_at timestamp DEFAULT now(),
    updated_at timestamp DEFAULT now(), deleted_at timestamptz, content_sha256 text);
CREATE TABLE conversations (
    conversation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_id uuid REFERENCES companies,
    session_id uuid, question text, answer text, response_time_ms integer, confidence real,
    cached boolean DEFAULT false, created_at timestamptz DEFAULT now(), user_id uuid);
CREATE TABLE conversation_analysis (
    analysis_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), conversation_id uuid, topic text, department text,
    sentiment text, resolved boolean, needs_hr_review boolean, missing_document boolean,
    analyzed_at timestamptz DEFAULT now());
CREATE TABLE hr_requests (
    request_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_id uuid REFERENCES companies ON DELETE CASCADE,
    user_id uuid REFERENCES users ON DELETE CASCADE, conversation_id uuid, question text NOT NULL,
    status text NOT NULL DEFAULT 'open', hr_reply text, handled_by uuid REFERENCES users ON DELETE SET NULL,
    handled_at timestamptz, created_at timestamptz NOT NULL DEFAULT now());
"""

MONDAY_8AM_RIYADH = datetime(2026, 12, 21, 5, tzinfo=timezone.utc)
RIYADH_OFFSET = timedelta(hours=3)


def run_sql(query, params=()):
    with psycopg2.connect(TEST_DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall() if cur.description else None


def migrate(*numbers):
    for number in numbers:
        (path,) = MIGRATIONS.glob(f"{number:03d}_*.sql")
        run_sql(path.read_text(encoding="utf-8"))


def company(name="Cedarline", plan="pro", timezone_name="Asia/Riyadh", report_day=1):
    return run_sql("""INSERT INTO companies (company_name, namespace, plan, timezone, report_day)
                      VALUES (%s, %s, %s, %s, %s) RETURNING company_id::text""",
                   (name, name.lower(), plan, timezone_name, report_day))[0][0]


def user(company_id, role, email, name=None):
    return run_sql("INSERT INTO users (company_id, full_name, email, role) VALUES (%s, %s, %s, %s) RETURNING user_id::text",
                   (company_id, name or email.split("@")[0].title(), email, role))[0][0]


def document(company_id, filename, review_by=None, status="ready", notice=None):
    return run_sql("""INSERT INTO documents (company_id, filename, version, status, pinecone_namespace, total_chunks,
                                             review_by, review_notice)
                      VALUES (%s, %s, 1, %s, 'ns', 3, %s, %s) RETURNING document_id::text""",
                   (company_id, filename, status, review_by, notice))[0][0]


def question(company_id, user_id, at, topic="annual_leave", resolved=True, hr_review=False, missing=False, text="Q?"):
    conversation_id = run_sql("""INSERT INTO conversations (company_id, user_id, question, answer, created_at)
                                 VALUES (%s, %s, %s, 'A', %s) RETURNING conversation_id""",
                              (company_id, user_id, text, at))[0][0]
    run_sql("""INSERT INTO conversation_analysis (conversation_id, topic, resolved, needs_hr_review, missing_document)
               VALUES (%s, %s, %s, %s, %s)""", (conversation_id, topic, resolved, hr_review, missing))


class DbTestCase(unittest.TestCase):
    def setUp(self):
        run_sql(SCHEMA)
        migrate(9, 10)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        run_sql(SCHEMA)
        migrate(9)
        self.acme = run_sql("INSERT INTO companies (company_name) VALUES ('Acme') RETURNING company_id::text")[0][0]

    def add(self, filename, status, uploaded):
        run_sql("""INSERT INTO documents (company_id, filename, version, status, pinecone_namespace, total_chunks, uploaded_at)
                   VALUES (%s, %s, 1, %s, 'ns', 1, %s)""", (self.acme, filename, status, uploaded))

    def review_dates(self):
        return dict(run_sql("SELECT filename, review_by FROM documents"))

    def test_existing_documents_get_a_date_a_year_after_upload(self):
        self.add("Ready.pdf", "ready", datetime(2026, 1, 15, 9))
        self.add("Archived.pdf", "archived", datetime(2025, 6, 1, 23, 30))
        self.add("Deleted.pdf", "deleted", datetime(2026, 3, 1))
        migrate(10)
        self.assertEqual(self.review_dates(),
                         {"Ready.pdf": date(2027, 1, 15), "Archived.pdf": date(2026, 6, 1), "Deleted.pdf": None})

    def test_new_uploads_default_to_a_year_out_and_a_rerun_keeps_cleared_dates(self):
        migrate(10)
        self.add("New.pdf", "ready", datetime.now())
        today = run_sql("SELECT CURRENT_DATE")[0][0]
        self.assertEqual(self.review_dates()["New.pdf"], run_sql("SELECT (%s + INTERVAL '12 months')::date", (today,))[0][0])
        run_sql("UPDATE documents SET review_by = NULL")
        migrate(10)
        self.assertEqual(self.review_dates(), {"New.pdf": None})

    def test_companies_default_to_monday_in_utc(self):
        migrate(10)
        self.assertEqual(run_sql("SELECT report_day, timezone FROM companies")[0], (1, None))
        with self.assertRaises(psycopg2.errors.CheckViolation):
            run_sql("UPDATE companies SET report_day = 8")

    def test_new_tables_are_closed_to_supabase_roles(self):
        migrate(10)
        for table in ("notification_settings", "scheduled_emails"):
            self.assertTrue(run_sql("SELECT relrowsecurity FROM pg_class WHERE oid = %s::regclass", (table,))[0][0])
            for role in ("anon", "authenticated"):
                self.assertFalse(run_sql("SELECT has_table_privilege(%s, %s, 'SELECT')", (role, table))[0][0])

    def test_rows_go_with_their_user_and_company(self):
        migrate(10)
        alice = user(self.acme, "admin", "alice@acme.example")
        crud.save_user_settings(alice, {"weekly_report": False})
        crud.claim(self.acme, "weekly_report", date(2026, 12, 21))
        run_sql("DELETE FROM users WHERE user_id = %s", (alice,))
        self.assertEqual(run_sql("SELECT count(*) FROM notification_settings")[0][0], 0)
        run_sql("DELETE FROM documents; DELETE FROM companies")
        self.assertEqual(run_sql("SELECT count(*) FROM scheduled_emails")[0][0], 0)


class SettingsTests(DbTestCase):
    def test_defaults_then_partial_changes(self):
        alice = user(company(), "admin", "alice@example.com")
        self.assertEqual(crud.get_user_settings(alice), {"language": "en", "weekly_report": True, "review_reminders": True})
        crud.save_user_settings(alice, {"language": "ar"})
        crud.save_user_settings(alice, {"weekly_report": False})
        self.assertEqual(crud.get_user_settings(alice), {"language": "ar", "weekly_report": False, "review_reminders": True})
        with self.assertRaises(psycopg2.errors.CheckViolation):
            crud.save_user_settings(alice, {"language": "fr"})

    def test_schedule(self):
        acme = company(timezone_name=None)
        self.assertEqual(crud.save_report_schedule(acme, 7, "Europe/London")["timezone"], "Europe/London")
        self.assertEqual((crud.get_company(acme)["report_day"], crud.get_company(acme)["timezone"]), (7, "Europe/London"))
        self.assertIsNone(crud.save_report_schedule("00000000-0000-0000-0000-000000000000", 1, None))
        self.assertEqual([c["company_id"] for c in crud.companies_on_plans(["pro"])], [acme])
        self.assertEqual(crud.companies_on_plans([]), [])


class RecipientTests(DbTestCase):
    def test_who_gets_what(self):
        acme, other = company(), company("Globex")
        admin = user(acme, "admin", "admin@acme.example")
        hr = user(acme, "hr", "hr@acme.example")
        quiet_hr = user(acme, "hr", "quiet@acme.example")
        user(acme, "employee", "staff@acme.example")
        user(other, "admin", "admin@globex.example")
        crud.save_user_settings(quiet_hr, {"weekly_report": False})
        crud.save_user_settings(admin, {"language": "ar", "review_reminders": False})
        crud.save_user_settings(hr, {"review_reminders": True})  # HR never gets review reminders

        weekly = crud.recipients(acme, crud.WEEKLY_REPORT)
        self.assertEqual([(p["email"], p["language"]) for p in weekly], [("admin@acme.example", "ar"), ("hr@acme.example", "en")])
        self.assertEqual(crud.recipients(acme, crud.REVIEW_REMINDER), [])
        crud.save_user_settings(admin, {"review_reminders": True})
        self.assertEqual([p["email"] for p in crud.recipients(acme, crud.REVIEW_REMINDER)], ["admin@acme.example"])


class ClaimTests(DbTestCase):
    day = date(2026, 12, 21)

    def setUp(self):
        super().setUp()
        self.acme = company()

    def claim(self):
        return crud.claim(self.acme, crud.WEEKLY_REPORT, self.day)

    def test_once_per_company_kind_and_day(self):
        self.assertTrue(self.claim())
        self.assertFalse(self.claim())
        self.assertTrue(crud.claim(self.acme, crud.REVIEW_REMINDER, self.day))
        self.assertTrue(crud.claim(self.acme, crud.WEEKLY_REPORT, self.day + timedelta(days=7)))
        crud.finish(self.acme, crud.WEEKLY_REPORT, self.day, "sent", 3)
        self.assertFalse(self.claim())
        self.assertEqual(run_sql("SELECT status, recipients, attempts FROM scheduled_emails WHERE period = %s AND kind = 'weekly_report'",
                                 (self.day,))[0], ("sent", 3, 1))

    def test_failures_are_retried_up_to_three_attempts(self):
        for attempt in range(1, crud.MAX_ATTEMPTS + 1):
            self.assertTrue(self.claim(), f"attempt {attempt}")
            crud.finish(self.acme, crud.WEEKLY_REPORT, self.day, "failed", error="x" * 2000)
        self.assertFalse(self.claim())
        self.assertEqual(run_sql("SELECT attempts, length(error) FROM scheduled_emails")[0], (3, 1000))

    def test_a_claim_abandoned_mid_send_is_taken_over_after_half_an_hour(self):
        self.assertTrue(self.claim())
        self.assertFalse(self.claim())
        run_sql("UPDATE scheduled_emails SET updated_at = now() - INTERVAL '31 minutes'")
        self.assertTrue(self.claim())


class WeeklyNumbersTests(DbTestCase):
    def test_counts_the_week_and_the_one_before(self):
        acme, other = company(), company("Globex")
        ana, ben = user(acme, "employee", "ana@acme.example"), user(acme, "employee", "ben@acme.example")
        start = datetime(2026, 12, 14, tzinfo=timezone.utc) - RIYADH_OFFSET
        end = start + timedelta(days=7)
        for hours in (1, 30, 100):
            question(acme, ana, start + timedelta(hours=hours), topic="annual_leave")
        question(acme, ben, start + timedelta(hours=2), topic="remote_work", resolved=False, hr_review=True, missing=True)
        question(acme, ben, start - timedelta(hours=1), topic="payroll")              # the week before
        question(acme, ben, end, topic="payroll")                                     # after: next report
        question(other, ana, start + timedelta(hours=5))                              # another company
        question(acme, user(acme, "employee", "cy@acme.example"), start + timedelta(hours=3), topic="small_talk")  # "hi"
        run_sql("INSERT INTO hr_requests (company_id, user_id, question, created_at) VALUES (%s, %s, 'a', %s), (%s, %s, 'b', %s)",
                (acme, ana, start - timedelta(days=3), acme, ben, start))
        run_sql("INSERT INTO hr_requests (company_id, user_id, question, status) VALUES (%s, %s, 'c', 'answered')", (acme, ana))

        numbers = crud.weekly_numbers(acme, start, end)
        self.assertEqual({k: numbers[k] for k in ("questions", "previous_questions", "people", "unresolved", "hr_review", "open_requests")},
                         {"questions": 4, "previous_questions": 1, "people": 2, "unresolved": 1, "hr_review": 1, "open_requests": 2})
        self.assertEqual(numbers["topics"], [{"topic": "annual_leave", "questions": 3}, {"topic": "remote_work", "questions": 1}])
        self.assertEqual(numbers["oldest_open_request"], start - timedelta(days=3))

        gaps = policy_gaps_crud.policy_gaps(acme, since=start, until=end)["gaps"]
        self.assertEqual([(g["topic"], g["questions"]) for g in gaps], [("remote_work", 1)])
        self.assertEqual(policy_gaps_crud.policy_gaps(acme, since=start, until=start + timedelta(hours=1))["gaps"], [])


class ReviewDateTests(DbTestCase):
    today = date(2026, 12, 21)

    def setUp(self):
        super().setUp()
        self.acme = company()
        self.admin = user(self.acme, "admin", "admin@acme.example", "Ada Admin")

    def test_documents_due_within_thirty_days_soonest_first(self):
        document(self.acme, "b-overdue.pdf", self.today - timedelta(days=3))
        document(self.acme, "a-soon.pdf", self.today + timedelta(days=30))
        document(self.acme, "later.pdf", self.today + timedelta(days=31))
        document(self.acme, "none.pdf", None)
        document(self.acme, "archived.pdf", self.today, status="archived")
        document(self.acme, "deleted.pdf", self.today, status="deleted")
        document(company("Globex"), "theirs.pdf", self.today)
        self.assertEqual([d["filename"] for d in crud.documents_for_review(self.acme, self.today)], ["b-overdue.pdf", "a-soon.pdf"])

    def test_notices_are_kept_unless_the_date_changed_meanwhile(self):
        kept = document(self.acme, "kept.pdf", self.today)
        moved = document(self.acme, "moved.pdf", self.today)
        docs = {d["document_id"]: d for d in crud.documents_for_review(self.acme, self.today)}
        run_sql("UPDATE documents SET review_by = %s WHERE document_id = %s", (self.today + timedelta(days=90), moved))
        crud.record_notices(self.acme, [(docs[kept], "overdue"), (docs[moved], "overdue")])
        self.assertEqual(dict(run_sql("SELECT filename, review_notice FROM documents")), {"kept.pdf": "overdue", "moved.pdf": None})

    def test_changing_or_reviewing_resets_the_reminders(self):
        doc = document(self.acme, "policy.pdf", self.today, notice="overdue")
        row = crud.set_review_date(self.acme, doc, self.today + timedelta(days=10))
        self.assertEqual((row["review_by"], row["reviewed_at"]), (self.today + timedelta(days=10), None))
        self.assertIsNone(run_sql("SELECT review_notice FROM documents")[0][0])

        run_sql("UPDATE documents SET review_notice = 'due_soon'")
        row = crud.mark_reviewed(self.acme, doc, self.admin, date(2027, 12, 21))
        self.assertEqual((row["review_by"], row["reviewed_by"]), (date(2027, 12, 21), "Ada Admin"))
        self.assertIsNotNone(row["reviewed_at"])
        self.assertEqual(run_sql("SELECT review_notice, reviewed_by::text FROM documents")[0], (None, self.admin))
        self.assertIsNone(crud.set_review_date(self.acme, doc, None)["review_by"])

    def test_other_companies_and_deleted_documents_are_out_of_reach(self):
        theirs = document(company("Globex"), "theirs.pdf", self.today)
        gone = document(self.acme, "gone.pdf", self.today, status="deleted")
        self.assertIsNone(crud.set_review_date(self.acme, theirs, None))
        self.assertIsNone(crud.mark_reviewed(self.acme, gone, self.admin, None))


class SchedulerPassTests(DbTestCase):
    """Whole run_due() passes: only deliver_email is replaced."""

    def setUp(self):
        super().setUp()
        self.acme = company()
        self.admin = user(self.acme, "admin", "admin@acme.example")
        self.hr = user(self.acme, "hr", "hr@acme.example")
        self.employee = user(self.acme, "employee", "ana@acme.example")
        self.free = company("Freebie", plan="free")
        user(self.free, "admin", "admin@freebie.example")
        self.sent = []
        for name, value in (("deliver_email", lambda msg, to, purpose: self.sent.append((to, msg["Subject"]))),
                            ("_smtp_config_problem", lambda: None)):
            p = mock.patch.object(runner, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_weekly_report_goes_out_once(self):
        question(self.acme, self.employee, MONDAY_8AM_RIYADH - timedelta(days=2))
        question(self.free, None, MONDAY_8AM_RIYADH - timedelta(days=2))
        self.assertEqual(runner.run_due(MONDAY_8AM_RIYADH - timedelta(minutes=1)), {})
        self.assertEqual(runner.run_due(MONDAY_8AM_RIYADH), {self.acme: {"weekly_report": "sent"}})
        self.assertEqual(sorted(to for to, _ in self.sent), ["admin@acme.example", "hr@acme.example"])
        self.assertTrue(all(subject == "Weekly HR report · Cedarline · Dec 14 – Dec 20, 2026" for _, subject in self.sent))
        self.assertEqual(runner.run_due(MONDAY_8AM_RIYADH + timedelta(minutes=10)), {})
        self.assertEqual(len(self.sent), 2)

    def test_a_quiet_week_sends_nothing(self):
        self.assertEqual(runner.run_due(MONDAY_8AM_RIYADH), {self.acme: {"weekly_report": "skipped"}})
        self.assertEqual(self.sent, [])

    def test_review_reminders_once_per_stage(self):
        doc = document(self.acme, "Leave policy.pdf", date(2026, 12, 31))
        thursday = datetime(2026, 12, 24, 6, tzinfo=timezone.utc)
        self.assertEqual(runner.run_due(thursday), {self.acme: {"review_reminders": "sent"}})
        self.assertEqual(self.sent, [("admin@acme.example", "Review reminder: 1 document · Cedarline")])
        self.assertEqual(run_sql("SELECT review_notice FROM documents WHERE document_id = %s", (doc,))[0][0], "due_soon")

        self.assertEqual(runner.run_due(thursday + timedelta(days=1)), {})  # nothing new the next day
        self.assertEqual(runner.run_due(datetime(2026, 12, 31, 5, tzinfo=timezone.utc)), {self.acme: {"review_reminders": "sent"}})
        self.assertEqual(run_sql("SELECT review_notice FROM documents")[0][0], "overdue")
        self.assertEqual(runner.run_due(datetime(2027, 1, 1, 5, tzinfo=timezone.utc)), {})
        self.assertEqual(len(self.sent), 2)


if __name__ == "__main__":
    unittest.main()
