"""Missing-policy suggestions, the CSV export queries and the analytics period against a real
PostgreSQL, with migration 009 applied on a throwaway database.

    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \\
        python -m unittest tests.test_insights_db -v

The suite refuses to run against anything but a local database, because it drops tables.
"""
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "app" / "database" / "migrations" / "009_policy_gap_reviews.sql"
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

if not TEST_DATABASE_URL:
    raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable local PostgreSQL database to run these tests.")
if urlparse(TEST_DATABASE_URL).hostname not in ("localhost", "127.0.0.1", "::1"):
    raise RuntimeError("TEST_DATABASE_URL must point at a local database: this suite drops and recreates tables.")

from tests import support  # noqa: E402,F401  (must run before any `app` import)

import psycopg2  # noqa: E402

from app.database.crud import analysis_crud, dashboard_analysis_crud, exports_crud, policy_gaps_crud  # noqa: E402

# The production columns these queries read (introspected), before migration 009.
SCHEMA = """
DROP TABLE IF EXISTS policy_gap_reviews, company_daily_usage, conversation_analysis, conversation_documents,
    hr_requests, invitations, llm_response_cache, conversations, documents, users, companies CASCADE;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated; END IF;
END $$;
CREATE TABLE companies (company_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_name text, namespace text);
CREATE TABLE users (
    user_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_id uuid REFERENCES companies, full_name text,
    email text, role text, phone text, created_at timestamptz DEFAULT now());
CREATE TABLE conversations (
    conversation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_id uuid REFERENCES companies,
    session_id uuid, question text, answer text, response_time_ms integer, confidence real,
    prompt_tokens integer, completion_tokens integer, cached boolean DEFAULT false,
    created_at timestamptz DEFAULT now(), user_id uuid);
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


def run_sql(query, params=()):
    with psycopg2.connect(TEST_DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall() if cur.description else None


def ago(**kw):
    return datetime.now(timezone.utc) - timedelta(**kw)


class InsightsDbTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run_sql(SCHEMA)
        sql = MIGRATION.read_text(encoding="utf-8")
        run_sql(sql)
        run_sql(sql)  # idempotent

    def setUp(self):
        run_sql("TRUNCATE companies CASCADE; TRUNCATE conversations, conversation_analysis CASCADE;")
        self.acme = run_sql("INSERT INTO companies (company_name) VALUES ('Acme') RETURNING company_id::text")[0][0]
        self.globex = run_sql("INSERT INTO companies (company_name) VALUES ('Globex') RETURNING company_id::text")[0][0]
        self.alice = self.person(self.acme, "Alice Admin", "admin")
        self.erin = self.person(self.acme, "Erin Employee", "employee")
        self.sam = self.person(self.acme, "Sam Staff", "employee")

    def person(self, company, name, role):
        email = name.lower().replace(" ", ".") + "@example.com"
        return run_sql("INSERT INTO users (company_id, full_name, email, role, phone) VALUES (%s, %s, %s, %s, '+100') RETURNING user_id::text",
                       (company, name, email, role))[0][0]

    def ask(self, question, topic="remote_work", user=None, company=None, when=None, missing=True,
            resolved=False, hr=False, analysed=True, answer="Not covered."):
        cid = run_sql(
            """INSERT INTO conversations (company_id, user_id, question, answer, confidence, created_at)
               VALUES (%s, %s, %s, %s, 0.25, %s) RETURNING conversation_id::text""",
            (company or self.acme, user or self.erin, question, answer, when or ago(hours=1)),
        )[0][0]
        if analysed:
            run_sql("""INSERT INTO conversation_analysis (conversation_id, topic, department, sentiment, resolved,
                                                         needs_hr_review, missing_document)
                       VALUES (%s, %s, 'HR', 'neutral', %s, %s, %s)""", (cid, topic, resolved, hr, missing))
        return cid


class PolicyGapTests(InsightsDbTestCase):
    def test_groups_missing_document_questions_by_topic_most_asked_first(self):
        self.ask("Can I work from Spain for a month?", user=self.erin, when=ago(days=3))
        self.ask("Can I work from another country?", user=self.sam, when=ago(days=1))
        self.ask("Is there a gym allowance?", topic="benefits", when=ago(days=2))
        self.ask("How many leave days?", topic="annual_leave", missing=False, resolved=True)  # answered
        self.ask("Work abroad?", company=self.globex, user=self.person(self.globex, "Gus", "employee"))

        result = policy_gaps_crud.policy_gaps(self.acme)
        self.assertEqual([g["topic"] for g in result["gaps"]], ["remote_work", "benefits"])
        remote = result["gaps"][0]
        self.assertEqual((remote["questions"], remote["people"]), (2, 2))
        self.assertEqual([s["question"] for s in remote["samples"]],
                         ["Can I work from another country?", "Can I work from Spain for a month?"])
        self.assertLess(remote["first_asked"], remote["last_asked"])
        self.assertIsNone(remote["handled_at"])
        self.assertEqual(result["handled"], [])

    def test_the_same_wording_is_shown_once_but_counted_each_time(self):
        self.ask("Can I work abroad?", when=ago(days=2))
        self.ask("  can I work ABROAD?", user=self.sam, when=ago(days=1))
        gap = policy_gaps_crud.policy_gaps(self.acme)["gaps"][0]
        self.assertEqual(gap["questions"], 2)
        self.assertEqual([s["question"] for s in gap["samples"]], ["  can I work ABROAD?"])

    def test_at_most_five_examples_newest_first(self):
        for i in range(8):
            self.ask(f"Question {i}", when=ago(hours=10 - i))
        gap = policy_gaps_crud.policy_gaps(self.acme)["gaps"][0]
        self.assertEqual(gap["questions"], 8)
        self.assertEqual([s["question"] for s in gap["samples"]], [f"Question {i}" for i in (7, 6, 5, 4, 3)])

    def test_the_period_leaves_out_older_questions(self):
        self.ask("Old question", when=ago(days=200))
        self.ask("New question", topic="benefits", when=ago(days=5))
        self.assertEqual([g["topic"] for g in policy_gaps_crud.policy_gaps(self.acme, since=ago(days=90))["gaps"]], ["benefits"])
        self.assertEqual(len(policy_gaps_crud.policy_gaps(self.acme)["gaps"]), 2)

    def test_unanalysed_questions_are_not_suggestions(self):
        self.ask("Not analysed yet", analysed=False)
        self.assertEqual(policy_gaps_crud.policy_gaps(self.acme), {"gaps": [], "handled": []})

    def test_marking_handled_hides_the_topic_until_someone_asks_again(self):
        self.ask("Can I work abroad?", when=ago(days=2))
        self.ask("Remote from Spain?", user=self.sam, when=ago(days=1))
        handled_at = policy_gaps_crud.mark_handled(self.acme, "remote_work", self.alice)

        result = policy_gaps_crud.policy_gaps(self.acme)
        self.assertEqual(result["gaps"], [])
        self.assertEqual(result["handled"], [{"topic": "remote_work", "questions": 2, "handled_at": handled_at,
                                              "handled_by": "Alice Admin"}])

        self.ask("Can I work from Italy?", when=ago(seconds=-5))  # after the mark
        gap = policy_gaps_crud.policy_gaps(self.acme)["gaps"][0]
        self.assertEqual((gap["questions"], gap["people"]), (1, 1))
        self.assertEqual([s["question"] for s in gap["samples"]], ["Can I work from Italy?"])
        self.assertEqual(gap["handled_at"], handled_at)

    def test_reopening_brings_the_questions_back(self):
        self.ask("Can I work abroad?")
        policy_gaps_crud.mark_handled(self.acme, "remote_work", self.alice)
        self.assertTrue(policy_gaps_crud.reopen(self.acme, "remote_work"))
        self.assertFalse(policy_gaps_crud.reopen(self.acme, "remote_work"))
        self.assertEqual(policy_gaps_crud.policy_gaps(self.acme)["gaps"][0]["questions"], 1)

    def test_marks_belong_to_one_company(self):
        gus = self.person(self.globex, "Gus", "employee")
        self.ask("Work abroad?", company=self.globex, user=gus)
        policy_gaps_crud.mark_handled(self.acme, "remote_work", self.alice)
        self.assertEqual(policy_gaps_crud.policy_gaps(self.globex)["gaps"][0]["questions"], 1)

    def test_marking_again_moves_the_mark_and_survives_its_author_leaving(self):
        first = policy_gaps_crud.mark_handled(self.acme, "benefits", self.alice)
        second = policy_gaps_crud.mark_handled(self.acme, "benefits", self.erin)
        self.assertGreaterEqual(second, first)
        run_sql("DELETE FROM users WHERE user_id = %s", (self.erin,))
        self.assertEqual(run_sql("SELECT handled_by FROM policy_gap_reviews"), [(None,)])

    def test_the_table_is_closed_to_supabase_clients(self):
        self.assertTrue(run_sql("SELECT relrowsecurity FROM pg_class WHERE relname = 'policy_gap_reviews'")[0][0])
        grants = run_sql("""SELECT count(*) FROM information_schema.role_table_grants
                            WHERE table_name = 'policy_gap_reviews' AND grantee IN ('anon', 'authenticated')""")[0][0]
        self.assertEqual(grants, 0)


class ExportQueryTests(InsightsDbTestCase):
    def test_questions_newest_first_with_their_analysis(self):
        self.ask("Old", when=ago(days=2), missing=False, resolved=True)
        self.ask("Flagged", when=ago(days=1), resolved=False, hr=True, missing=False)
        self.ask("Missing", when=ago(hours=1))
        self.ask("Unanalysed", analysed=False, when=ago(minutes=1))

        rows = exports_crud.questions(self.acme)
        self.assertEqual([r[3] for r in rows], ["Unanalysed", "Missing", "Flagged", "Old"])
        self.assertEqual(rows[1][1:3], ("Erin Employee", "employee"))
        self.assertEqual(rows[1][6:12], ("remote_work", "HR", "neutral", False, False, True))
        self.assertEqual(rows[0][6:12], (None,) * 6)

        self.assertEqual([r[3] for r in exports_crud.questions(self.acme, which="flagged")], ["Missing", "Flagged"])
        self.assertEqual([r[3] for r in exports_crud.questions(self.acme, which="missing")], ["Missing"])
        self.assertEqual([r[3] for r in exports_crud.questions(self.acme, since=ago(hours=2))], ["Unanalysed", "Missing"])

    def test_only_the_companys_own_rows(self):
        gus = self.person(self.globex, "Gus", "employee")
        self.ask("Theirs", company=self.globex, user=gus)
        run_sql("INSERT INTO hr_requests (company_id, user_id, question) VALUES (%s, %s, 'Theirs')", (self.globex, gus))
        self.assertEqual(exports_crud.questions(self.acme), [])
        self.assertEqual(exports_crud.hr_requests(self.acme), [])
        self.assertEqual([r[0] for r in exports_crud.people(self.globex)], ["Gus"])

    def test_hr_requests_with_who_handled_them(self):
        run_sql("""INSERT INTO hr_requests (company_id, user_id, question, status, hr_reply, handled_by, handled_at, created_at)
                   VALUES (%s, %s, 'Visa help?', 'answered', 'See Omar.', %s, now(), now() - interval '1 day')""",
                (self.acme, self.erin, self.alice))
        run_sql("INSERT INTO hr_requests (company_id, user_id, question) VALUES (%s, %s, 'Parking?')", (self.acme, self.sam))
        rows = exports_crud.hr_requests(self.acme)
        self.assertEqual([r[3] for r in rows], ["Parking?", "Visa help?"])
        self.assertEqual(rows[1][1:3], ("Erin Employee", "erin.employee@example.com"))
        self.assertEqual(rows[1][4:7], ("answered", "See Omar.", "Alice Admin"))
        self.assertEqual(len(exports_crud.hr_requests(self.acme, since=ago(hours=1))), 1)

    def test_people(self):
        rows = exports_crud.people(self.acme)
        self.assertEqual({r[0] for r in rows}, {"Alice Admin", "Erin Employee", "Sam Staff"})
        self.assertEqual(len(rows[0]), 5)


class AnalyticsPeriodTests(InsightsDbTestCase):
    def test_the_period_applies_to_every_figure(self):
        self.ask("Old", when=ago(days=40), topic="benefits", missing=False, resolved=True)
        self.ask("New", when=ago(days=2), resolved=False)
        everything = analysis_crud.get_company_analytics(self.acme)
        recent = analysis_crud.get_company_analytics(self.acme, since=ago(days=30))
        self.assertEqual(everything["overview"]["total_questions"], 2)
        self.assertEqual(recent["overview"]["total_questions"], 1)
        self.assertEqual(recent["overview"]["unresolved_questions"], 1)
        self.assertEqual([t["topic"] for t in recent["topics"]], ["remote_work"])
        self.assertEqual(sum(s["count"] for s in recent["sentiment_distribution"]), 1)
        self.assertEqual(len(recent["questions_over_time"]), 1)


class SmallTalkTests(InsightsDbTestCase):
    """Greetings and thanks are stored, but HR and admins see questions only."""

    def test_no_figure_counts_small_talk(self):
        self.ask("How many leave days?", topic="annual_leave", missing=False, resolved=True)
        run_sql("UPDATE conversations SET confidence = 0.25, response_time_ms = 900")
        before = analysis_crud.get_company_analytics(self.acme)
        greeting = self.ask("hello", topic="small_talk", user=self.sam, when=ago(days=3), missing=False, resolved=True)
        run_sql("UPDATE conversations SET confidence = 1, response_time_ms = 1 WHERE conversation_id = %s", (greeting,))
        self.assertEqual(analysis_crud.get_company_analytics(self.acme), before)
        self.assertEqual(before["overview"]["active_users"], 1)

    def test_exports_leave_small_talk_out(self):
        self.ask("hello", topic="small_talk")
        self.ask("Work abroad?")
        self.assertEqual([r[3] for r in exports_crud.questions(self.acme)], ["Work abroad?"])

    def test_recent_questions_by_topic(self):
        for i in range(11):
            self.ask(f"Leave {i}", topic="annual_leave", when=ago(hours=50 - i))
        self.ask("Work abroad?", when=ago(days=5))
        self.ask("Just asked", analysed=False, when=ago(minutes=1))
        self.ask("thanks", topic="small_talk", when=ago(seconds=5))
        self.ask("Theirs", company=self.globex, user=self.person(self.globex, "Gus", "employee"))
        recent = lambda topic=None: [q["question"] for q in dashboard_analysis_crud.recent_questions(self.acme, topic)]
        self.assertEqual(recent(), ["Just asked"] + [f"Leave {i}" for i in range(10, 1, -1)])
        self.assertEqual(recent("annual_leave"), [f"Leave {i}" for i in range(10, 0, -1)])
        self.assertEqual(recent("remote_work"), ["Work abroad?"])  # older than the ten newest, still found
        self.assertEqual(recent("small_talk"), [])
        self.assertEqual(recent("nope"), [])

    def test_labelling_older_small_talk(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from scripts import label_small_talk
        self.ask("hello?", topic="other", hr=True)
        self.ask("Hello, how many leave days?", topic="annual_leave")
        topics = lambda: sorted(run_sql("SELECT topic, needs_hr_review, missing_document, resolved FROM conversation_analysis"))
        before = topics()
        with redirect_stdout(StringIO()) as out:
            label_small_talk.main([])
        self.assertIn("1 message(s) to label", out.getvalue())
        self.assertEqual(topics(), before)  # only listed
        with redirect_stdout(StringIO()) as out:
            label_small_talk.main(["--apply"])
            label_small_talk.main(["--apply"])
        self.assertIn("0 message(s) labelled", out.getvalue())
        self.assertEqual(topics(), [("annual_leave", False, True, False), ("small_talk", False, False, True)])


if __name__ == "__main__":
    unittest.main()
