"""Slack against a real PostgreSQL: migration 014 and the queries behind it (company isolation, one
workspace per company, late removals, who counts as a member, a chat's recent turns).

    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \\
        python -m unittest tests.test_slack_db -v

The suite refuses to run against anything but a local database, because it drops tables.
"""
import os
import time
import unittest
import uuid
from pathlib import Path
from urllib.parse import urlparse

MIGRATION = Path(__file__).resolve().parents[1] / "app" / "database" / "migrations" / "014_slack.sql"
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

if not TEST_DATABASE_URL:
    raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable local PostgreSQL database to run these tests.")
if urlparse(TEST_DATABASE_URL).hostname not in ("localhost", "127.0.0.1", "::1"):
    raise RuntimeError("TEST_DATABASE_URL must point at a local database: this suite drops and recreates tables.")

from tests import support  # noqa: E402,F401  (must run before any `app` import)

import psycopg2  # noqa: E402

from app.database.crud import chat_app_crud, slack_crud  # noqa: E402

SCHEMA = """
DROP TABLE IF EXISTS public.slack_connections, public.conversations, public.users, public.companies CASCADE;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated; END IF;
END $$;
DROP SCHEMA IF EXISTS auth CASCADE;
CREATE SCHEMA auth;
CREATE TABLE auth.users (id uuid PRIMARY KEY, deleted_at timestamptz, banned_until timestamptz);
CREATE TABLE public.companies (
    company_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_name text NOT NULL, namespace text UNIQUE,
    plan text NOT NULL DEFAULT 'max');
CREATE TABLE public.users (
    user_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_id uuid NOT NULL REFERENCES public.companies,
    full_name text, email text NOT NULL UNIQUE, role text NOT NULL, phone text);
CREATE TABLE public.conversations (
    conversation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_id uuid NOT NULL, user_id uuid, session_id uuid,
    question text, answer text, created_at timestamptz NOT NULL DEFAULT now());
"""


def run_sql(query, params=()):
    with psycopg2.connect(TEST_DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall() if cur.description else None


def company(name):
    return run_sql("INSERT INTO companies (company_name, namespace) VALUES (%s, %s) RETURNING company_id::text",
                   (name, name.lower()))[0][0]


def member(company_id, email, role="employee"):
    user_id = run_sql("INSERT INTO users (company_id, email, role) VALUES (%s, %s, %s) RETURNING user_id::text",
                      (company_id, email, role))[0][0]
    run_sql("INSERT INTO auth.users (id) VALUES (%s)", (user_id,))
    return user_id


def connect(company_id, team="T1", token="encrypted"):
    return slack_crud.save(company_id, team, f"Team {team}", "UBOT", token, str(uuid.uuid4()))


class SlackDbTests(unittest.TestCase):
    def setUp(self):
        run_sql(SCHEMA)
        run_sql(MIGRATION.read_text(encoding="utf-8"))
        self.a, self.b = company("Acme"), company("Birch")

    def test_the_migration_runs_twice_and_keeps_the_table_private(self):
        connect(self.a)
        run_sql(MIGRATION.read_text(encoding="utf-8"))
        self.assertIsNotNone(slack_crud.for_company(self.a))
        self.assertTrue(run_sql("SELECT relrowsecurity FROM pg_class WHERE oid = 'public.slack_connections'::regclass")[0][0])
        for role in ("anon", "authenticated"):
            self.assertFalse(run_sql("SELECT has_table_privilege(%s, 'public.slack_connections', 'SELECT')", (role,))[0][0])

    def test_one_slack_workspace_belongs_to_one_company(self):
        connect(self.a)
        with self.assertRaises(slack_crud.TeamTaken):
            connect(self.b)
        connect(self.b, "T2")
        with self.assertRaises(slack_crud.TeamTaken):  # also when replacing an existing connection
            connect(self.b, "T1")
        self.assertEqual(slack_crud.for_team("T1")["company_id"], self.a)
        self.assertEqual(slack_crud.for_team("T2")["company_id"], self.b)
        self.assertEqual(slack_crud.for_team("T1")["plan"], "max")

    def test_connecting_again_replaces_and_disconnecting_touches_one_company(self):
        connect(self.a, token="old")
        connect(self.a, "T3", token="new")
        connect(self.b, "T2")
        self.assertIsNone(slack_crud.for_team("T1"))
        self.assertEqual(slack_crud.for_company(self.a)["bot_token"], "new")
        self.assertEqual(slack_crud.remove(self.a)["team_id"], "T3")
        self.assertIsNone(slack_crud.remove(self.a))
        self.assertIsNotNone(slack_crud.for_company(self.b))

    def test_a_late_removal_leaves_a_newer_connection(self):
        connect(self.a)
        self.assertIsNone(slack_crud.remove_team("T1", time.time() - 3600))
        self.assertIsNotNone(slack_crud.for_company(self.a))
        self.assertEqual(slack_crud.remove_team("T1", time.time() + 60)["company_id"], self.a)
        self.assertIsNone(slack_crud.for_company(self.a))

    def test_deleting_the_company_deletes_its_connection(self):
        connect(self.a)
        run_sql("DELETE FROM companies WHERE company_id = %s", (self.a,))
        self.assertIsNone(slack_crud.for_team("T1"))

    def test_members_are_found_by_email_in_their_own_company_only(self):
        sara = member(self.a, "Sara@Acme.example", "hr")
        found = chat_app_crud.member_by_email(self.a, " sara@acme.EXAMPLE ")
        self.assertEqual((found["profile"]["user_id"], found["profile"]["role"], found["namespace"]), (sara, "hr", "acme"))
        self.assertIsNone(chat_app_crud.member_by_email(self.b, "sara@acme.example"))
        self.assertIsNone(chat_app_crud.member_by_email(self.a, "%@acme.example"))
        for column, value in (("deleted_at", "now()"), ("banned_until", "now() + interval '1 day'")):
            run_sql(f"UPDATE auth.users SET {column} = {value} WHERE id = %s", (sara,))
            self.assertIsNone(chat_app_crud.member_by_email(self.a, "sara@acme.example"))
            run_sql(f"UPDATE auth.users SET {column} = NULL WHERE id = %s", (sara,))
        run_sql("UPDATE auth.users SET banned_until = now() - interval '1 day' WHERE id = %s", (sara,))
        self.assertIsNotNone(chat_app_crud.member_by_email(self.a, "sara@acme.example"))

    def test_recent_turns_are_this_persons_in_this_chat(self):
        sara, omar, chat, other = member(self.a, "s@a.example"), member(self.a, "o@a.example"), str(uuid.uuid4()), str(uuid.uuid4())

        def turn(question, user=sara, session=chat, minutes=1, company_id=self.a):
            run_sql("INSERT INTO conversations (company_id, user_id, session_id, question, answer, created_at) "
                    "VALUES (%s, %s, %s, %s, 'a', now() - make_interval(mins => %s))", (company_id, user, session, question, minutes))

        for i in range(5):
            turn(f"q{i}", minutes=10 - i)
        turn("too old", minutes=31)
        turn("someone else", user=omar)
        turn("another chat", session=other)
        turn("another company", company_id=self.b)
        turns = chat_app_crud.recent_turns(self.a, sara, chat, 30, 3)
        self.assertEqual([t["question"] for t in turns], ["q2", "q3", "q4"])


if __name__ == "__main__":
    unittest.main()
