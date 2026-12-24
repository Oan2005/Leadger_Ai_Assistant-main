"""Plans and usage counters against a real PostgreSQL: migration 008, the daily question counter
(including concurrent questions at the limit), member counts, plan changes, the storage limit and
the document list, on a throwaway database.

    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \\
        python -m unittest tests.test_plans_db -v

The suite refuses to run against anything but a local database, because it drops tables.
"""
import os
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "app" / "database" / "migrations" / "008_company_plans.sql"
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

if not TEST_DATABASE_URL:
    raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable local PostgreSQL database to run these tests.")
if urlparse(TEST_DATABASE_URL).hostname not in ("localhost", "127.0.0.1", "::1"):
    raise RuntimeError("TEST_DATABASE_URL must point at a local database: this suite drops and recreates tables.")

from tests import support  # noqa: E402,F401  (must run before any `app` import)

import psycopg2  # noqa: E402

from app.database.crud import company_crud, plan_crud  # noqa: E402
from app.database.crud.documents_crud import list_company_documents  # noqa: E402
from app.plans import PLANS  # noqa: E402

# The tables migration 008 touches, as they are before it (only the columns these tests need).
BASE_SCHEMA = """
DROP TABLE IF EXISTS public.document_departments, public.user_departments, public.departments,
                     public.company_daily_usage, public.documents, public.invitations, public.users,
                     public.companies CASCADE;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated; END IF;
END $$;
CREATE TABLE public.companies (
    company_id   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_name text NOT NULL,
    created_at   timestamp DEFAULT now(),
    namespace    text UNIQUE
);
CREATE TABLE public.users (
    user_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies (company_id),
    full_name  text,
    email      text NOT NULL UNIQUE,
    role       text NOT NULL,
    created_at timestamptz DEFAULT now()
);
CREATE TABLE public.invitations (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email       text NOT NULL,
    company_id  uuid NOT NULL REFERENCES public.companies (company_id) ON DELETE CASCADE,
    expires_at  timestamptz NOT NULL,
    accepted_at timestamptz,
    revoked_at  timestamptz
);
CREATE TABLE public.documents (
    document_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id         uuid,
    uploaded_by        uuid,
    filename           text NOT NULL,
    version            integer NOT NULL,
    status             text NOT NULL,
    pinecone_namespace text NOT NULL,
    total_chunks       integer NOT NULL,
    uploaded_at        timestamp DEFAULT now(),
    deleted_at         timestamptz
);
"""

DAY = date(2026, 12, 24)


def run_sql(sql, params=()):
    with psycopg2.connect(TEST_DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else None


def company(name, plan=None):
    namespace = f"{name.lower()}-{uuid.uuid4().hex[:6]}"
    if plan is None:
        row = run_sql("INSERT INTO companies (company_name, namespace) VALUES (%s, %s) RETURNING company_id::text",
                      (name, namespace))
    else:
        row = run_sql("INSERT INTO companies (company_name, namespace, plan) VALUES (%s, %s, %s) RETURNING company_id::text",
                      (name, namespace, plan))
    return row[0][0]


def relativedelta_years(years):
    """The gap to the same day ``years`` later, as PostgreSQL's ``+ INTERVAL 'N years'`` counts it."""
    today = datetime.now(timezone.utc).date()  # the test database runs in UTC
    try:
        later = today.replace(year=today.year + years)
    except ValueError:  # Feb 29
        later = today.replace(year=today.year + years, day=28)
    return later - today


def namespace_of(company_id):
    return run_sql("SELECT namespace FROM companies WHERE company_id = %s", (company_id,))[0][0]


class MigrationTests(unittest.TestCase):
    def setUp(self):
        run_sql(BASE_SCHEMA)
        run_sql(MIGRATION.read_text(encoding="utf-8"))

    def test_existing_companies_keep_todays_limits_and_new_ones_start_free(self):
        run_sql(BASE_SCHEMA)
        run_sql("INSERT INTO companies (company_name, namespace) VALUES ('Before', 'before')")
        sql = MIGRATION.read_text(encoding="utf-8")
        run_sql(sql)
        run_sql(sql)  # idempotent
        self.assertEqual(run_sql("SELECT plan FROM companies WHERE namespace = 'before'"), [("pro",)])
        self.assertEqual(plan_crud.get_company_plan_key(company("After")), "free")

    def test_only_known_plans_can_be_stored(self):
        with self.assertRaises(psycopg2.errors.CheckViolation):
            company("Weird", plan="enterprise")

    def test_the_counter_is_not_exposed_to_supabase_clients(self):
        rls = run_sql("SELECT relrowsecurity FROM pg_class WHERE relname = 'company_daily_usage'")[0][0]
        self.assertTrue(rls)
        grants = run_sql("""SELECT count(*) FROM information_schema.role_table_grants
                            WHERE table_name = 'company_daily_usage' AND grantee IN ('anon', 'authenticated')""")[0][0]
        self.assertEqual(grants, 0)


class PlanDbTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run_sql(BASE_SCHEMA)
        run_sql(MIGRATION.read_text(encoding="utf-8"))

    def setUp(self):
        run_sql("TRUNCATE companies CASCADE")


class DailyQuestionTests(PlanDbTestCase):
    def test_counts_up_to_the_plan_limit_then_refuses(self):
        acme = company("Acme", plan="free")
        limit = PLANS["free"].questions_per_day
        self.assertTrue(all(plan_crud.reserve_question(acme, DAY) for _ in range(limit)))
        self.assertFalse(plan_crud.reserve_question(acme, DAY))
        self.assertEqual(plan_crud.questions_used(acme, DAY), limit)

    def test_each_day_and_each_company_has_its_own_count(self):
        acme, globex = company("Acme", plan="free"), company("Globex", plan="free")
        for _ in range(PLANS["free"].questions_per_day):
            plan_crud.reserve_question(acme, DAY)
        self.assertFalse(plan_crud.reserve_question(acme, DAY))
        self.assertTrue(plan_crud.reserve_question(acme, date(2026, 12, 25)))
        self.assertTrue(plan_crud.reserve_question(globex, DAY))
        self.assertEqual(plan_crud.questions_used(globex, DAY), 1)

    def test_concurrent_questions_never_pass_the_limit(self):
        acme = company("Acme", plan="free")
        limit = PLANS["free"].questions_per_day
        for _ in range(limit - 5):
            plan_crud.reserve_question(acme, DAY)
        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(lambda _: plan_crud.reserve_question(acme, DAY), range(20)))
        self.assertEqual(results.count(True), 5)
        self.assertEqual(plan_crud.questions_used(acme, DAY), limit)

    def test_a_given_back_question_can_be_asked_again(self):
        acme = company("Acme", plan="free")
        for _ in range(PLANS["free"].questions_per_day):
            plan_crud.reserve_question(acme, DAY)
        plan_crud.release_question(acme, DAY)
        self.assertTrue(plan_crud.reserve_question(acme, DAY))

    def test_release_never_goes_below_zero(self):
        acme = company("Acme")
        plan_crud.release_question(acme, DAY)  # no row yet
        plan_crud.reserve_question(acme, DAY)
        plan_crud.release_question(acme, DAY)
        plan_crud.release_question(acme, DAY)
        self.assertEqual(plan_crud.questions_used(acme, DAY), 0)

    def test_an_upgrade_applies_to_the_same_day(self):
        acme = company("Acme", plan="free")
        for _ in range(PLANS["free"].questions_per_day):
            plan_crud.reserve_question(acme, DAY)
        self.assertFalse(plan_crud.reserve_question(acme, DAY))
        plan_crud.set_company_plan(acme, "pro")
        self.assertTrue(plan_crud.reserve_question(acme, DAY))

    def test_an_unknown_company_is_not_counted(self):
        self.assertFalse(plan_crud.reserve_question(str(uuid.uuid4()), DAY))

    def test_deleting_the_company_removes_its_counts(self):
        acme = company("Acme")
        plan_crud.reserve_question(acme, DAY)
        run_sql("DELETE FROM companies WHERE company_id = %s", (acme,))
        self.assertEqual(run_sql("SELECT count(*) FROM company_daily_usage")[0][0], 0)


class MemberUsageTests(PlanDbTestCase):
    def test_counts_members_and_live_invitations_only(self):
        acme, globex = company("Acme"), company("Globex")
        for i in range(3):
            run_sql("INSERT INTO users (company_id, email, role) VALUES (%s, %s, 'employee')", (acme, f"p{i}@acme.example.com"))
        run_sql("INSERT INTO users (company_id, email, role) VALUES (%s, 'x@globex.example.org', 'admin')", (globex,))
        live = "NOW() + INTERVAL '1 day'"
        for email, expires, accepted, revoked in (
            ("pending@new.example.com", live, None, None),
            ("Second@New.example.com", live, None, None),
            ("expired@new.example.com", "NOW() - INTERVAL '1 hour'", None, None),
            ("accepted@new.example.com", live, "NOW()", None),
            ("revoked@new.example.com", live, None, "NOW()"),
        ):
            run_sql(f"""INSERT INTO invitations (email, company_id, expires_at, accepted_at, revoked_at)
                        VALUES (%s, %s, {expires}, {accepted or 'NULL'}, {revoked or 'NULL'})""", (email, acme))

        self.assertEqual(plan_crud.member_usage(acme), (3, 2))
        self.assertEqual(plan_crud.member_usage(acme, exclude_email=" second@new.example.com "), (3, 1))
        self.assertEqual(plan_crud.member_usage(globex), (1, 0))


class SetPlanTests(PlanDbTestCase):
    def test_by_namespace_ignoring_case_or_by_id(self):
        acme = company("Acme", plan="free")
        changed = plan_crud.set_company_plan(namespace_of(acme).upper(), "max")
        self.assertEqual((changed["company_id"], changed["old_plan"], changed["plan"]), (acme, "free", "max"))
        self.assertEqual(plan_crud.set_company_plan(acme, "pro")["old_plan"], "max")
        self.assertEqual(plan_crud.get_company_plan_key(acme), "pro")

    def test_no_match_changes_nothing(self):
        acme = company("Acme", plan="free")
        self.assertIsNone(plan_crud.set_company_plan("nobody", "max"))
        self.assertEqual(plan_crud.get_company_plan_key(acme), "free")

    def test_lists_every_company(self):
        company("Acme", plan="free")
        company("Globex", plan="max")
        self.assertEqual([(r["company_name"], r["plan"]) for r in plan_crud.list_company_plans()],
                         [("Acme", "free"), ("Globex", "max")])


class StorageLimitTests(PlanDbTestCase):
    def stored(self, count):
        stats = {"namespaces": {}}
        return mock.patch.object(company_crud.index, "describe_index_stats",
                                 side_effect=lambda: {"namespaces": {self.namespace: {"vector_count": count}}} if count else stats)

    def test_uploads_are_checked_against_the_plans_chunk_limit(self):
        acme = company("Acme", plan="free")
        self.namespace = namespace_of(acme)
        limit = PLANS["free"].chunks
        with self.stored(limit - 10):
            self.assertTrue(company_crud.can_add_to_namespace(acme, 10))
            self.assertFalse(company_crud.can_add_to_namespace(acme, 11))
        plan_crud.set_company_plan(acme, "pro")
        with self.stored(limit - 10):
            self.assertTrue(company_crud.can_add_to_namespace(acme, 11))

    def test_stats_report_the_plan_limit_even_when_nothing_is_stored(self):
        acme = company("Acme", plan="free")
        self.namespace = namespace_of(acme)
        with self.stored(0):
            kb = company_crud.get_namespace_index_stats(acme)["knowleadge_base"]
        self.assertEqual((kb["used_vectors"], kb["remaining_vectors"], kb["chunk_limit"]), (0, 1_000, 1_000))
        with self.stored(250):
            kb = company_crud.get_namespace_index_stats(acme)["knowleadge_base"]
        self.assertEqual((kb["remaining_vectors"], kb["usage_precentage"]), (750, "25.0%"))


class DocumentListTests(PlanDbTestCase):
    def setUp(self):
        super().setUp()
        # The list includes review dates (migration 010) and who can see each document (012).
        for name in ("010_scheduled_emails.sql", "012_department_documents.sql"):
            run_sql((ROOT / "app" / "database" / "migrations" / name).read_text(encoding="utf-8"))

    def test_live_documents_newest_first_with_their_uploader(self):
        acme, globex = company("Acme"), company("Globex")
        uploader = run_sql("""INSERT INTO users (company_id, full_name, email, role)
                              VALUES (%s, 'Alice Admin', 'alice@acme.example.com', 'admin') RETURNING user_id::text""",
                           (acme,))[0][0]
        for filename, status, minutes_ago, owner in (
            ("Old.pdf", "ready", 60, acme), ("New.pdf", "ready", 1, acme), ("Archived.pdf", "archived", 30, acme),
            ("Gone.pdf", "deleted", 0, acme), ("Theirs.pdf", "ready", 0, globex),
        ):
            run_sql("""INSERT INTO documents (company_id, uploaded_by, filename, version, status, pinecone_namespace,
                                              total_chunks, uploaded_at)
                       VALUES (%s, %s, %s, 1, %s, 'ns', 4, now() - make_interval(mins => %s))""",
                    (owner, uploader, filename, status, minutes_ago))

        docs = list_company_documents(acme)
        self.assertEqual([d["filename"] for d in docs], ["New.pdf", "Archived.pdf", "Old.pdf"])
        self.assertEqual(docs[1]["status"], "archived")
        self.assertEqual(docs[0]["uploaded_by"], "Alice Admin")
        self.assertEqual(docs[0]["total_chunks"], 4)
        self.assertTrue(docs[0]["uploaded_at"].endswith("Z"))
        # New documents get a review date a year out; none has been reviewed yet.
        self.assertEqual(docs[0]["review_by"], (datetime.now(timezone.utc).date() + relativedelta_years(1)).isoformat())
        self.assertEqual((docs[0]["reviewed_at"], docs[0]["reviewed_by"]), (None, None))
        # Visible to everyone unless an admin restricts it.
        self.assertEqual((docs[0]["restricted"], docs[0]["department_ids"]), (False, []))


if __name__ == "__main__":
    unittest.main()
