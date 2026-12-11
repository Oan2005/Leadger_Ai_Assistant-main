"""HR requests against a real PostgreSQL: the endpoints, SQL and role checks run for real, on a
throwaway database rebuilt from scratch with `app/database/migrations/006_hr_requests.sql` applied.

    docker run -d --rm --name leadger-invite-test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=leadger_test \
        -p 127.0.0.1:55432:5432 postgres:17-alpine
    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \
        python -m unittest tests.test_hr_requests_db -v

The suite refuses to run against anything but a local database, because it drops tables.
"""
import os
import sys
import types
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "app" / "database" / "migrations" / "006_hr_requests.sql"
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

if not TEST_DATABASE_URL:
    raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable local PostgreSQL database to run these tests.")
if urlparse(TEST_DATABASE_URL).hostname not in ("localhost", "127.0.0.1", "::1"):
    raise RuntimeError("TEST_DATABASE_URL must point at a local database: this suite drops and recreates tables.")

# Before any app import, so the connection pool binds to the test database (see test_invitations.py).
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
for name, value in {"SUPABASE_URL": "http://127.0.0.1:9", "SUPABASE_KEY": "test-anon-key",
                    "SUPABASE_SERVICE_ROLE_KEY": "test-service-key", "PINECONE_API_KEY": "test-pinecone-key", "RATE_LIMITS_ENABLED": "false"}.items():
    os.environ[name] = value
# Pinecone connects at import time; these endpoints never touch it. Same stub as test_invitations.py,
# and only when no other test module installed one first.
if "app.RAG.vector_database.pinecone_client" not in sys.modules:
    _pinecone_stub = types.ModuleType("app.RAG.vector_database.pinecone_client")
    _pinecone_stub.pc = mock.MagicMock()
    _pinecone_stub.index = mock.MagicMock()
    _pinecone_stub.create_namespace = mock.MagicMock(return_value=True)
    _pinecone_stub.connect_to_namespace = mock.MagicMock()
    sys.modules["app.RAG.vector_database.pinecone_client"] = _pinecone_stub

import psycopg2  # noqa: E402
from fastapi import FastAPI, Header, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth.user_auth import get_current_user  # noqa: E402
from app.routes.hr_requests_route import hr_requests_route  # noqa: E402

BASE_SCHEMA = """
DROP TABLE IF EXISTS public.hr_requests, public.conversations, public.invitations, public.users,
                     public.companies CASCADE;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated; END IF;
END $$;
CREATE TABLE public.companies (
    company_id   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_name text NOT NULL,
    namespace    text UNIQUE
);
CREATE TABLE public.users (
    user_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies (company_id),
    full_name  text,
    email      text NOT NULL UNIQUE,
    role       text NOT NULL CHECK (role = ANY (ARRAY['admin', 'hr', 'employee'])),
    created_at timestamptz DEFAULT now(),
    phone      text
);
CREATE TABLE public.conversations (
    conversation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid, session_id uuid, user_id uuid, question text, answer text,
    response_time_ms integer, confidence real, prompt_tokens integer, completion_tokens integer,
    cached boolean, created_at timestamptz DEFAULT now()
);
"""


def run_sql(sql: str, params=()):
    with psycopg2.connect(TEST_DATABASE_URL) as conn, conn.cursor() as cur:
        conn.autocommit = True
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else None


def fake_current_user(x_test_user: str | None = Header(default=None)):
    """Stands in for the Supabase token check; role checks and profile lookups stay real."""
    if not x_test_user:
        raise HTTPException(status_code=401, detail="Invalid authentication")
    return SimpleNamespace(id=x_test_user)


class HRRequestsDBTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run_sql(BASE_SCHEMA)
        migration = MIGRATION.read_text(encoding="utf-8")
        run_sql(migration)
        run_sql(migration)  # safe to run twice
        app = FastAPI()
        app.include_router(hr_requests_route)
        app.dependency_overrides[get_current_user] = fake_current_user
        cls.client = TestClient(app)

    def setUp(self):
        run_sql("TRUNCATE public.hr_requests, public.conversations, public.users, public.companies CASCADE")
        self.acme = self._company("Acme")
        self.globex = self._company("Globex")
        self.erin = self._user(self.acme, "Erin Employee", "employee")
        self.eve = self._user(self.acme, "Eve Employee", "employee")
        self.harry = self._user(self.acme, "Harry HR", "hr")
        self.alice = self._user(self.acme, "Alice Admin", "admin")
        self.gina = self._user(self.globex, "Gina HR", "hr")

    def _company(self, name):
        return str(run_sql("INSERT INTO companies (company_name, namespace) VALUES (%s, %s) RETURNING company_id",
                           (name, name.lower()))[0][0])

    def _user(self, company_id, name, role):
        return str(run_sql("INSERT INTO users (company_id, full_name, email, role) VALUES (%s, %s, %s, %s) "
                           "RETURNING user_id", (company_id, name, f"{uuid.uuid4().hex}@x.example.com", role))[0][0])

    def _turn(self, company_id, user_id, answer):
        return str(run_sql("INSERT INTO conversations (company_id, user_id, question, answer, confidence) "
                           "VALUES (%s, %s, 'q', %s, 0.2) RETURNING conversation_id",
                           (company_id, user_id, answer))[0][0])

    def call(self, method, path, user, **kwargs):
        return getattr(self.client, method)(path, headers={"x-test-user": user}, **kwargs)

    def file(self, user, question="Can I get a new laptop?", conversation_id=None):
        res = self.call("post", "/hr-requests", user, json={"question": question, "conversation_id": conversation_id})
        self.assertIn(res.status_code, (200, 201), res.text)
        return res.json()

    # -- tests ----------------------------------------------------------------------------------

    def test_full_flow(self):
        turn = self._turn(self.acme, self.erin, "I couldn't find that in the documents.")
        filed = self.file(self.erin, conversation_id=turn)
        self.assertTrue(filed["created"])
        request_id = filed["request"]["request_id"]

        queue = self.call("get", "/hr-requests", self.harry).json()
        self.assertEqual(queue["open_count"], 1)
        [item] = queue["requests"]
        self.assertEqual((item["asker_name"], item["status"]), ("Erin Employee", "open"))
        self.assertEqual(item["assistant_answer"], "I couldn't find that in the documents.")

        res = self.call("post", f"/hr-requests/{request_id}/reply", self.harry, json={"reply": "Ask IT for one."})
        self.assertEqual(res.json()["request"]["status"], "answered")
        self.assertEqual(self.call("post", f"/hr-requests/{request_id}/reply", self.alice,
                                   json={"reply": "Again"}).status_code, 409)

        [mine] = self.call("get", "/hr-requests/mine", self.erin).json()["requests"]
        self.assertEqual((mine["status"], mine["hr_reply"]), ("answered", "Ask IT for one."))
        queue = self.call("get", "/hr-requests", self.alice).json()
        self.assertEqual(queue["open_count"], 0)
        self.assertEqual(queue["requests"][0]["handled_by_name"], "Harry HR")

    def test_filing_the_same_turn_twice_returns_the_first_request(self):
        turn = str(uuid.uuid4())  # not stored yet: the chat turn is persisted in the background
        first = self.file(self.erin, conversation_id=turn)
        second = self.file(self.erin, question="different text", conversation_id=turn)
        self.assertFalse(second["created"])
        self.assertEqual(second["request"]["request_id"], first["request"]["request_id"])
        res = self.call("post", "/hr-requests", self.eve, json={"question": "q", "conversation_id": turn})
        self.assertEqual(res.status_code, 409)

    def test_companies_are_isolated(self):
        request_id = self.file(self.erin)["request"]["request_id"]
        self.assertEqual(self.call("get", "/hr-requests", self.gina).json(), {"requests": [], "open_count": 0})
        for action, body in [("reply", {"reply": "Not yours"}), ("close", None)]:
            res = self.call("post", f"/hr-requests/{request_id}/{action}", self.gina, json=body)
            self.assertEqual(res.status_code, 404)
        self.assertEqual(run_sql("SELECT status FROM hr_requests")[0][0], "open")

    def test_employees_only_see_their_own_requests(self):
        self.file(self.erin)
        self.assertEqual(self.call("get", "/hr-requests/mine", self.eve).json(), {"requests": []})
        self.assertEqual(self.call("get", "/hr-requests", self.eve).status_code, 403)

    def test_someone_elses_turn_never_shows_its_answer(self):
        eves_turn = self._turn(self.acme, self.eve, "Eve's private answer")
        self.file(self.erin, conversation_id=eves_turn)
        [item] = self.call("get", "/hr-requests", self.harry).json()["requests"]
        self.assertIsNone(item["assistant_answer"])

    def test_close_without_reply(self):
        request_id = self.file(self.erin)["request"]["request_id"]
        res = self.call("post", f"/hr-requests/{request_id}/close", self.harry)
        self.assertEqual((res.json()["request"]["status"], res.json()["request"]["hr_reply"]), ("closed", None))
        self.assertEqual(self.call("get", "/hr-requests", self.harry, params={"status": "open"}).json()["requests"], [])

    def test_removing_the_asker_removes_their_requests(self):
        self.file(self.erin)
        run_sql("DELETE FROM users WHERE user_id = %s", (self.erin,))
        self.assertEqual(run_sql("SELECT COUNT(*) FROM hr_requests")[0][0], 0)


if __name__ == "__main__":
    unittest.main()
