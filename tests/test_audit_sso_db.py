"""Phase 5 against a real PostgreSQL: migration 013, the audit log's queries (company isolation,
filters, the page cursor, the purge, entries that can't be edited) and the Google/Microsoft sign-in
lookups (domains, invitations, rejoin blocks, verified identities).

    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \\
        python -m unittest tests.test_audit_sso_db -v

The suite refuses to run against anything but a local database, because it drops tables.
"""
import json
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "app" / "database" / "migrations" / "013_audit_log_and_sso.sql"
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

if not TEST_DATABASE_URL:
    raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable local PostgreSQL database to run these tests.")
if urlparse(TEST_DATABASE_URL).hostname not in ("localhost", "127.0.0.1", "::1"):
    raise RuntimeError("TEST_DATABASE_URL must point at a local database: this suite drops and recreates tables.")

from tests import support  # noqa: E402,F401  (must run before any `app` import)

import psycopg2  # noqa: E402

from app.database.crud import audit_crud, sso_crud  # noqa: E402

# The production tables these queries touch, as they are before migration 013, and a stand-in for
# Supabase's auth.identities.
SCHEMA = """
DROP TABLE IF EXISTS public.audit_log, public.sso_join_blocks, public.invitations, public.users, public.companies CASCADE;
DROP FUNCTION IF EXISTS public.audit_log_read_only() CASCADE;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated; END IF;
END $$;
DROP SCHEMA IF EXISTS auth CASCADE;
CREATE SCHEMA auth;
CREATE TABLE auth.identities (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id uuid NOT NULL, provider text NOT NULL,
    identity_data jsonb NOT NULL, last_sign_in_at timestamptz, created_at timestamptz DEFAULT now());
CREATE TABLE public.companies (
    company_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_name text NOT NULL,
    created_at timestamp DEFAULT now(), namespace text UNIQUE,
    plan text NOT NULL DEFAULT 'free' CHECK (plan IN ('free', 'pro', 'max')));
CREATE TABLE public.users (
    user_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_id uuid NOT NULL REFERENCES public.companies,
    full_name text, email text NOT NULL UNIQUE, role text NOT NULL, created_at timestamptz DEFAULT now(), phone text);
CREATE TABLE public.invitations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), email text NOT NULL,
    company_id uuid NOT NULL REFERENCES public.companies (company_id) ON DELETE CASCADE,
    role text NOT NULL, token_hash text NOT NULL UNIQUE, created_by uuid, expires_at timestamptz NOT NULL,
    accepted_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(), phone text UNIQUE,
    revoked_at timestamptz, revoked_by uuid);
"""


def run_sql(query, params=()):
    with psycopg2.connect(TEST_DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall() if cur.description else None


def migrate():
    run_sql(MIGRATION.read_text(encoding="utf-8"))


def company(name, plan="max"):
    return run_sql("INSERT INTO companies (company_name, namespace, plan) VALUES (%s, %s, %s) RETURNING company_id::text",
                   (name, name.lower(), plan))[0][0]


def entry(company_id, action="member.invited", actor=None, at=None, **extra):
    """An entry written straight to the table, so a test can choose when it happened."""
    actor = actor or {}
    return run_sql(
        """INSERT INTO audit_log (company_id, actor_user_id, actor_name, actor_email, actor_role, action, target_label,
                                  details, created_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now())) RETURNING audit_id::text""",
        (company_id, actor.get("user_id"), actor.get("full_name"), actor.get("email"), actor.get("role"), action,
         extra.get("target_label"), json.dumps(extra.get("details") or {}), at),
    )[0][0]


class MigrationTests(unittest.TestCase):
    def setUp(self):
        run_sql(SCHEMA)
        migrate()

    def test_runs_twice(self):
        migrate()
        self.assertEqual(run_sql("SELECT count(*) FROM pg_constraint WHERE conname = 'companies_sso_domain_check'")[0][0], 1)

    def test_existing_companies_need_nothing(self):
        acme = company("Acme")
        self.assertEqual(sso_crud.company_settings(acme)["sso_required"], False)
        self.assertIsNone(sso_crud.company_settings(acme)["sso_domain"])

    def test_nothing_is_reachable_through_supabases_public_api(self):
        for table in ("audit_log", "sso_join_blocks"):
            for role in ("anon", "authenticated"):
                with self.subTest(table=table, role=role):
                    self.assertFalse(run_sql("SELECT has_table_privilege(%s, %s, 'SELECT')", (role, f"public.{table}"))[0][0])
            self.assertTrue(run_sql("SELECT relrowsecurity FROM pg_class WHERE oid = %s::regclass", (f"public.{table}",))[0][0])

    def test_entries_cannot_be_edited_but_go_with_their_company(self):
        acme = company("Acme")
        audit_id = entry(acme)
        with self.assertRaises(psycopg2.Error) as caught:
            run_sql("UPDATE audit_log SET action = 'member.removed' WHERE audit_id = %s", (audit_id,))
        self.assertIn("audit log entries cannot be changed", str(caught.exception))
        run_sql("DELETE FROM companies WHERE company_id = %s", (acme,))
        self.assertEqual(run_sql("SELECT count(*) FROM audit_log")[0][0], 0)

    def test_action_names_are_checked(self):
        acme = company("Acme")
        for bad in ("Member.Invited", "member", "member.invited; drop", ""):
            with self.subTest(bad=bad), self.assertRaises(psycopg2.errors.CheckViolation):
                entry(acme, action=bad)

    def test_domains_are_checked_and_unique(self):
        acme, globex = company("Acme"), company("Globex")
        for bad in ("Acme.com", "acme", "-acme.com", "acme..com", "@acme.com"):
            with self.subTest(bad=bad), self.assertRaises(psycopg2.errors.CheckViolation):
                run_sql("UPDATE companies SET sso_domain = %s WHERE company_id = %s", (bad, acme))
        sso_crud.save_settings(acme, True, "acme.com")
        with self.assertRaises(sso_crud.DomainTaken):
            sso_crud.save_settings(globex, False, "acme.com")
        # Any number of companies can have no domain.
        sso_crud.save_settings(globex, True, None)
        self.assertEqual(sso_crud.company_for_domain("acme.com")["company_id"], acme)
        self.assertIsNone(sso_crud.company_for_domain("globex.com"))


class AuditCrudTests(unittest.TestCase):
    def setUp(self):
        run_sql(SCHEMA)
        migrate()
        self.acme, self.globex = company("Acme"), company("Globex")
        self.omar = {"user_id": str(uuid.uuid4()), "full_name": "Omar", "email": "omar@acme.com", "role": "admin"}
        self.lina = {"user_id": str(uuid.uuid4()), "full_name": "Lina", "email": "lina@acme.com", "role": "hr"}

    def test_insert_and_read_back(self):
        audit_crud.insert({"company_id": self.acme, "actor_user_id": self.omar["user_id"], "actor_name": "Omar",
                           "actor_email": "omar@acme.com", "actor_role": "admin", "action": "document.uploaded",
                           "target_type": "document", "target_id": "doc-1", "target_label": "Leave policy.pdf",
                           "details": {"version": 2, "when": datetime(2026, 1, 1)}, "ip_address": "203.0.113.9",
                           "user_agent": "Mozilla"})
        [row] = audit_crud.list_entries(self.acme)
        self.assertEqual((row["action"], row["target_label"], row["ip_address"]), ("document.uploaded", "Leave policy.pdf", "203.0.113.9"))
        self.assertEqual(row["details"], {"version": 2, "when": "2026-01-01 00:00:00"})
        self.assertEqual(row["actor_user_id"], self.omar["user_id"])

    def test_each_company_only_sees_its_own(self):
        mine = entry(self.acme)
        theirs = entry(self.globex)
        self.assertEqual([r["audit_id"] for r in audit_crud.list_entries(self.acme)], [mine])
        self.assertIsNone(audit_crud.entry_time(self.acme, theirs))
        self.assertIsNotNone(audit_crud.entry_time(self.globex, theirs))

    def test_filters(self):
        now = datetime.now(timezone.utc)
        old = entry(self.acme, "member.invited", self.omar, at=now - timedelta(days=40))
        doc = entry(self.acme, "document.deleted", self.lina, at=now - timedelta(days=1))
        sign_in = entry(self.acme, "auth.signed_in", self.omar, at=now)
        ids = lambda **kw: [r["audit_id"] for r in audit_crud.list_entries(self.acme, **kw)]  # noqa: E731
        self.assertEqual(ids(), [sign_in, doc, old])
        self.assertEqual(ids(prefix="document"), [doc])
        self.assertEqual(ids(prefix="member"), [old])
        self.assertEqual(ids(actor_id=self.omar["user_id"]), [sign_in, old])
        self.assertEqual(ids(since=now - timedelta(days=30)), [sign_in, doc])
        # A prefix only matches whole areas.
        entry(self.acme, "approved_answer.created", self.omar, at=now)
        self.assertEqual(len(ids(prefix="approved_answer")), 1)
        self.assertEqual(ids(prefix="approved"), [])

    def test_pages_never_skip_or_repeat_entries_written_at_the_same_moment(self):
        at = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        written = {entry(self.acme, at=at) for _ in range(7)} | {entry(self.acme, at=at - timedelta(seconds=1)) for _ in range(3)}
        seen, before = [], None
        while True:
            page = audit_crud.list_entries(self.acme, before=before, limit=3)
            seen += [r["audit_id"] for r in page]
            if len(page) < 3:
                break
            before = (audit_crud.entry_time(self.acme, page[-1]["audit_id"]), page[-1]["audit_id"])
        self.assertEqual(len(seen), 10)
        self.assertEqual(set(seen), written)

    def test_actors_by_their_latest_name(self):
        entry(self.acme, actor=self.omar, at=datetime(2026, 1, 1, tzinfo=timezone.utc))
        entry(self.acme, actor={**self.omar, "full_name": "Omar Haddad"}, at=datetime(2026, 2, 1, tzinfo=timezone.utc))
        entry(self.acme, actor=self.lina)
        entry(self.acme, "auth.sign_in_failed")  # no actor
        entry(self.globex, actor={"user_id": str(uuid.uuid4()), "full_name": "Someone else"})
        self.assertEqual(audit_crud.actors(self.acme), [
            {"user_id": self.lina["user_id"], "name": "Lina", "email": "lina@acme.com"},
            {"user_id": self.omar["user_id"], "name": "Omar Haddad", "email": "omar@acme.com"},
        ])

    def test_purge_removes_only_old_entries_of_every_company(self):
        now = datetime.now(timezone.utc)
        entry(self.acme, at=now - timedelta(days=400))
        entry(self.globex, at=now - timedelta(days=366))
        kept = {entry(self.acme, at=now - timedelta(days=10)), entry(self.globex)}
        self.assertEqual(audit_crud.purge_older_than(365), 2)
        self.assertEqual({r[0] for r in run_sql("SELECT audit_id::text FROM audit_log")}, kept)


class SsoCrudTests(unittest.TestCase):
    def setUp(self):
        run_sql(SCHEMA)
        migrate()
        self.acme, self.globex = company("Acme"), company("Globex")

    def invite(self, company_id, email, created_at=None, **state):
        return run_sql(
            """INSERT INTO invitations (email, company_id, role, token_hash, expires_at, created_at, accepted_at, revoked_at)
               VALUES (%s, %s, 'employee', %s, %s, COALESCE(%s, now()), %s, %s) RETURNING id::text""",
            (email, company_id, uuid.uuid4().hex, state.get("expires_at", datetime.now(timezone.utc) + timedelta(days=7)),
             created_at, state.get("accepted_at"), state.get("revoked_at")),
        )[0][0]

    def test_settings_round_trip(self):
        saved = sso_crud.save_settings(self.acme, True, "acme.com")
        self.assertEqual(saved, {"company_id": self.acme, "company_name": "Acme", "plan": "max",
                                 "sso_required": True, "sso_domain": "acme.com"})
        self.assertEqual(sso_crud.company_settings(self.acme), saved)
        self.assertIsNone(sso_crud.save_settings(str(uuid.uuid4()), True, None))
        self.assertIsNone(sso_crud.company_settings(str(uuid.uuid4())))

    def test_the_newest_invitation_that_can_still_be_accepted(self):
        now = datetime.now(timezone.utc)
        self.invite(self.acme, "sara@acme.com", now - timedelta(days=3))
        newest = self.invite(self.globex, " Sara@ACME.com ", now - timedelta(days=1))
        self.invite(self.acme, "sara@acme.com", now, accepted_at=now)
        self.invite(self.acme, "sara@acme.com", now, revoked_at=now)
        self.invite(self.acme, "sara@acme.com", now, expires_at=now - timedelta(minutes=1))
        found = sso_crud.pending_invitation("sara@acme.com")
        self.assertEqual((found["id"], found["company_id"]), (newest, self.globex))
        self.assertIsNone(sso_crud.pending_invitation("nobody@acme.com"))

    def test_rejoin_blocks(self):
        self.assertFalse(sso_crud.rejoining_blocked(self.acme, "sara@acme.com"))
        sso_crud.block_rejoining(self.acme, " Sara@Acme.com ")
        sso_crud.block_rejoining(self.acme, "sara@acme.com")  # again: no error
        self.assertTrue(sso_crud.rejoining_blocked(self.acme, "SARA@acme.com"))
        self.assertFalse(sso_crud.rejoining_blocked(self.globex, "sara@acme.com"))
        self.assertEqual(run_sql("SELECT count(*) FROM sso_join_blocks")[0][0], 1)

    def test_only_identities_whose_email_the_provider_confirmed(self):
        user = str(uuid.uuid4())

        def identity(provider, email, verified, last_sign_in=None):
            run_sql("INSERT INTO auth.identities (user_id, provider, identity_data, last_sign_in_at) VALUES (%s, %s, %s, %s)",
                    (user, provider, json.dumps({"email": email, "email_verified": verified}), last_sign_in))

        now = datetime.now(timezone.utc)
        identity("google", "Omar@Acme.com", True, now - timedelta(days=2))
        identity("azure", "omar@globex.com", True, now)
        identity("azure", "omar@initech.com", False, now)  # Microsoft didn't confirm it
        identity("github", "omar@hooli.com", True, now)  # not a provider Leadger offers
        self.assertEqual(sso_crud.verified_identities(user), [
            {"provider": "azure", "email": "omar@globex.com"},
            {"provider": "google", "email": "omar@acme.com"},
        ])
        self.assertFalse(sso_crud.only_sso_identities(user))  # the github identity
        newcomer = str(uuid.uuid4())
        run_sql("INSERT INTO auth.identities (user_id, provider, identity_data) VALUES (%s, 'google', '{}')", (newcomer,))
        self.assertTrue(sso_crud.only_sso_identities(newcomer))
        run_sql("INSERT INTO auth.identities (user_id, provider, identity_data) VALUES (%s, 'email', '{}')", (newcomer,))
        self.assertFalse(sso_crud.only_sso_identities(newcomer))

    def test_remove_profile(self):
        user = run_sql("INSERT INTO users (company_id, email, role) VALUES (%s, 'sara@acme.com', 'employee') RETURNING user_id::text",
                       (self.acme,))[0][0]
        sso_crud.remove_profile(user)
        self.assertEqual(run_sql("SELECT count(*) FROM users")[0][0], 0)


if __name__ == "__main__":
    unittest.main()
