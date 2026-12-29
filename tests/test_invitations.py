"""Invitation management tests: statuses, revocation, link invalidation and multi-tenant isolation.

They run the real endpoints and SQL against a throwaway PostgreSQL database that is rebuilt from
scratch with the production `invitations` / `users` / `companies` constraints, and then the real
`app/database/migrations/002_invitation_revocation.sql` and `003_invitation_roles.sql` are applied on top. Supabase Auth, Pinecone
and SMTP are replaced with fakes, so nothing leaves the machine.

    docker run -d --rm --name leadger-invite-test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=leadger_test \
        -p 127.0.0.1:55432:5432 postgres:17-alpine
    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \
        python -m unittest discover -s tests -t . -v

The suite refuses to run against anything but a local database, because it drops tables.
"""
import hashlib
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
MIGRATIONS = [ROOT / "app" / "database" / "migrations" / name
              for name in ("002_invitation_revocation.sql", "003_invitation_roles.sql",
                           "004_company_namespace_unique_ci.sql", "008_company_plans.sql",
                           "012_department_documents.sql", "013_audit_log_and_sso.sql")]
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

if not TEST_DATABASE_URL:
    raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable local PostgreSQL database to run these tests.")
if urlparse(TEST_DATABASE_URL).hostname not in ("localhost", "127.0.0.1", "::1"):
    raise RuntimeError("TEST_DATABASE_URL must point at a local database: this suite drops and recreates tables.")

# Set before any app import: the modules call load_dotenv(), which never overrides existing variables,
# so the real .env credentials are not used and the connection pool binds to the test database.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
for name, value in {
    "SUPABASE_URL": "http://127.0.0.1:9",
    "SUPABASE_KEY": "test-anon-key",
    "SUPABASE_SERVICE_ROLE_KEY": "test-service-key",
    "PINECONE_API_KEY": "test-pinecone-key",
    "RATE_LIMITS_ENABLED": "false",
    "SMTP_USER": "",
    "SMTP_PASSWORD": "",
}.items():
    os.environ[name] = value

# Pinecone connects at import time; the invitation code never touches it.
_pinecone_stub = types.ModuleType("app.RAG.vector_database.pinecone_client")
_pinecone_stub.pc = mock.MagicMock()
_pinecone_stub.index = mock.MagicMock()
_pinecone_stub.create_namespace = mock.MagicMock(return_value=True)
_pinecone_stub.connect_to_namespace = mock.MagicMock()
sys.modules["app.RAG.vector_database.pinecone_client"] = _pinecone_stub

import psycopg2  # noqa: E402
from fastapi import FastAPI, Header, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import Auth_endpoint  # noqa: E402
from app.auth.user_auth import get_current_user  # noqa: E402
from app.database.crud import invitation_crud  # noqa: E402
from app.features.invitation import routes as invitation_feature  # noqa: E402
from app.routes.invitations_route import invitations_route  # noqa: E402
from app import usage_limits  # noqa: E402

BASE_SCHEMA = """
DROP TABLE IF EXISTS public.audit_log, public.sso_join_blocks, public.document_departments, public.user_departments, public.departments, public.documents,
                     public.company_daily_usage, public.invitations, public.users, public.companies CASCADE;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated; END IF;
END $$;
DROP SCHEMA IF EXISTS auth CASCADE;
CREATE SCHEMA auth;
CREATE TABLE auth.users (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), email text,
                         deleted_at timestamptz, banned_until timestamptz, is_anonymous boolean NOT NULL DEFAULT false);
CREATE TABLE auth.sessions (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                            user_id uuid NOT NULL REFERENCES auth.users (id) ON DELETE CASCADE,
                            created_at timestamptz DEFAULT now(), not_after timestamptz);

-- Mirrors production (introspected): constraint names matter, the backend maps them to messages.
CREATE TABLE public.companies (
    company_id   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_name text NOT NULL,
    created_at   timestamp DEFAULT now(),
    namespace    text CONSTRAINT companies_namespace_key UNIQUE
);
CREATE TABLE public.users (
    user_id    uuid CONSTRAINT hr_users_pkey PRIMARY KEY DEFAULT gen_random_uuid()
               CONSTRAINT users_auth_user_id_fkey REFERENCES auth.users (id) ON DELETE CASCADE,
    company_id uuid NOT NULL CONSTRAINT hr_users_company_id_fkey REFERENCES public.companies (company_id),
    full_name  text,
    email      text NOT NULL CONSTRAINT hr_users_email_key UNIQUE,
    role       text NOT NULL CONSTRAINT hr_users_role_check CHECK (role = ANY (ARRAY['admin', 'hr', 'employee'])),
    created_at timestamptz DEFAULT now(),
    phone      text
);
CREATE TABLE public.invitations (
    id          uuid CONSTRAINT invitations_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
    email       text NOT NULL,
    company_id  uuid NOT NULL CONSTRAINT invitations_company_id_fkey REFERENCES public.companies (company_id) ON DELETE CASCADE,
    role        text NOT NULL CONSTRAINT invitations_role_check CHECK (role = ANY (ARRAY['hr', 'employee'])),
    token_hash  text NOT NULL CONSTRAINT invitations_token_hash_key UNIQUE,
    created_by  uuid NOT NULL CONSTRAINT invitations_created_by_fkey REFERENCES auth.users (id),
    expires_at  timestamptz NOT NULL,
    accepted_at timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now(),
    phone       text CONSTRAINT invitations_phone_key UNIQUE
);
-- Only what migration 012 (department documents) alters.
CREATE TABLE public.documents (
    document_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id  uuid REFERENCES public.companies (company_id),
    status      text NOT NULL DEFAULT 'ready'
);
"""


def sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def db():
    conn = psycopg2.connect(TEST_DATABASE_URL)
    conn.autocommit = True
    return conn


def run_sql(sql: str, params=()):
    with db() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else None


def apply_migration():
    for migration in MIGRATIONS:
        run_sql(migration.read_text(encoding="utf-8"))


def fake_current_user(x_test_user: str | None = Header(default=None)):
    """Stands in for the Supabase token check; the role check in require_admin stays real (reads the DB)."""
    if not x_test_user:
        raise HTTPException(status_code=401, detail="Invalid authentication")
    return SimpleNamespace(id=x_test_user)


def make_app() -> FastAPI:
    app = FastAPI()
    app.include_router(Auth_endpoint.auth_router)
    app.include_router(invitations_route)
    app.dependency_overrides[get_current_user] = fake_current_user
    return app


class FakeSupabaseAdmin:
    """Records auth-account calls and mirrors them into the stub auth.users table."""

    def __init__(self, on_create=None):
        self.created, self.deleted = [], []
        self._on_create = on_create
        self.auth = SimpleNamespace(admin=SimpleNamespace(create_user=self._create_user, delete_user=self._delete_user))

    def _create_user(self, attrs):
        user_id = str(uuid.uuid4())
        run_sql("INSERT INTO auth.users (id, email) VALUES (%s, %s)", (user_id, attrs["email"]))
        self.created.append(attrs["email"])
        if self._on_create:
            self._on_create()
        return SimpleNamespace(user=SimpleNamespace(id=user_id))

    def _delete_user(self, user_id):
        run_sql("DELETE FROM auth.users WHERE id = %s", (user_id,))
        self.deleted.append(user_id)


class InvitationTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run_sql(BASE_SCHEMA)
        apply_migration()
        cls.client = TestClient(make_app())

    def setUp(self):
        run_sql("TRUNCATE auth.users, public.companies CASCADE")
        self.company_a = self._company("Acme")
        self.company_b = self._company("Globex")
        self.admin_a = self._user(self.company_a, "Alice Admin", "alice@acme.example.com", "admin", "+100000001")
        self.hr_a = self._user(self.company_a, "Harry HR", "harry@acme.example.com", "hr", "+100000002")
        self.employee_a = self._user(self.company_a, "Erin Employee", "erin@acme.example.com", "employee", "+100000003")
        self.admin_b = self._user(self.company_b, "Bob Admin", "bob@globex.example.org", "admin", "+200000001")

        self.pending = self._invite(self.company_a, self.admin_a, "pending@newhire.example.com", "+300000001", minutes_old=1)
        self.accepted = self._invite(self.company_a, self.admin_a, "accepted@newhire.example.com", "+300000002", minutes_old=2, accepted=True)
        self.expired = self._invite(self.company_a, self.admin_a, "expired@newhire.example.com", "+300000003", minutes_old=3, expired=True)
        self.other_company = self._invite(self.company_b, self.admin_b, "pending@globex.example.org", "+400000001", minutes_old=1)

    # -- fixtures -------------------------------------------------------------------------------

    def _company(self, name):
        return str(run_sql("INSERT INTO companies (company_name, namespace) VALUES (%s, %s) RETURNING company_id",
                           (name, name.lower()))[0][0])

    def _user(self, company_id, name, email, role, phone):
        user_id = str(uuid.uuid4())
        run_sql("INSERT INTO auth.users (id, email) VALUES (%s, %s)", (user_id, email))
        run_sql("INSERT INTO users (user_id, company_id, full_name, email, role, phone) VALUES (%s, %s, %s, %s, %s, %s)",
                (user_id, company_id, name, email, role, phone))
        return user_id

    def _invite(self, company_id, admin_id, email, phone, minutes_old=0, accepted=False, expired=False, role="employee"):
        token = f"tok-{uuid.uuid4()}"
        expires = "NOW() - INTERVAL '1 hour'" if expired else "NOW() + INTERVAL '24 hours'"
        row = run_sql(
            f"""INSERT INTO invitations (email, company_id, role, token_hash, created_by, expires_at, phone, created_at, accepted_at)
                VALUES (%s, %s, %s, %s, %s, {expires}, %s, NOW() - make_interval(mins => %s),
                        CASE WHEN %s THEN NOW() ELSE NULL END)
                RETURNING id""",
            (email, company_id, role, sha(token), admin_id, phone, minutes_old, accepted),
        )
        return SimpleNamespace(id=str(row[0][0]), token=token, email=email, phone=phone)

    def _row(self, invitation_id):
        return run_sql("SELECT accepted_at, revoked_at, revoked_by::text FROM invitations WHERE id = %s", (invitation_id,))[0]

    def as_user(self, user_id):
        return {"X-Test-User": user_id}

    def list_as(self, user_id):
        return self.client.get("/admin/invitations", headers=self.as_user(user_id))

    def revoke_as(self, user_id, invitation_id):
        return self.client.post(f"/admin/invitations/{invitation_id}/revoke", headers=self.as_user(user_id))


class ListInvitationsTests(InvitationTestCase):
    def test_lists_every_status_for_own_company_newest_first(self):
        self.assertEqual(self.revoke_as(self.admin_a, self.pending.id).status_code, 200)
        fresh = self._invite(self.company_a, self.admin_a, "fresh@newhire.example.com", "+300000009", minutes_old=0)

        res = self.list_as(self.admin_a)
        self.assertEqual(res.status_code, 200)
        rows = res.json()["invitations"]
        by_id = {r["id"]: r for r in rows}

        self.assertEqual(by_id[fresh.id]["status"], "pending")
        self.assertEqual(by_id[self.pending.id]["status"], "revoked")
        self.assertEqual(by_id[self.accepted.id]["status"], "accepted")
        self.assertEqual(by_id[self.expired.id]["status"], "expired")
        self.assertEqual([r["id"] for r in rows], [fresh.id, self.pending.id, self.accepted.id, self.expired.id])

        self.assertEqual(by_id[fresh.id]["phone"], "+300000009")
        self.assertEqual(by_id[fresh.id]["role"], "employee")
        self.assertEqual(by_id[fresh.id]["invited_by"], "Alice Admin")
        self.assertEqual(by_id[self.pending.id]["revoked_by"], "Alice Admin")
        self.assertIsNotNone(by_id[self.accepted.id]["accepted_at"])

    def test_never_exposes_token_hashes_or_company_ids(self):
        row = self.list_as(self.admin_a).json()["invitations"][0]
        self.assertNotIn("token_hash", row)
        self.assertNotIn("company_id", row)
        self.assertNotIn("created_by", row)

    def test_lists_the_departments_an_invitation_puts_people_in(self):
        (sales,), (gone,) = (run_sql("INSERT INTO departments (company_id, name) VALUES (%s, %s) RETURNING department_id::text",
                                     (self.company_a, name))[0] for name in ("Sales", "Gone"))
        run_sql("UPDATE invitations SET department_ids = ARRAY[%s, %s]::uuid[] WHERE id = %s", (sales, gone, self.pending.id))
        run_sql("DELETE FROM departments WHERE department_id = %s", (gone,))
        rows = {r["id"]: r["department_ids"] for r in self.list_as(self.admin_a).json()["invitations"]}
        self.assertEqual(rows[self.pending.id], [sales])
        self.assertEqual(rows[self.accepted.id], [])

    def test_accepted_wins_over_expiry(self):
        run_sql("UPDATE invitations SET expires_at = NOW() - INTERVAL '1 day' WHERE id = %s", (self.accepted.id,))
        statuses = {r["id"]: r["status"] for r in self.list_as(self.admin_a).json()["invitations"]}
        self.assertEqual(statuses[self.accepted.id], "accepted")

    def test_revoked_wins_over_expiry(self):
        self.revoke_as(self.admin_a, self.pending.id)
        run_sql("UPDATE invitations SET expires_at = NOW() - INTERVAL '1 day' WHERE id = %s", (self.pending.id,))
        statuses = {r["id"]: r["status"] for r in self.list_as(self.admin_a).json()["invitations"]}
        self.assertEqual(statuses[self.pending.id], "revoked")

    def test_empty_company_gets_empty_list(self):
        run_sql("DELETE FROM invitations WHERE company_id = %s", (self.company_b,))
        res = self.list_as(self.admin_b)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"invitations": []})


class RevokeTests(InvitationTestCase):
    def test_revokes_pending_invitation(self):
        res = self.revoke_as(self.admin_a, self.pending.id)
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["invitation"]["id"], self.pending.id)
        self.assertEqual(body["invitation"]["status"], "revoked")
        self.assertEqual(body["invitation"]["revoked_by"], "Alice Admin")
        self.assertIsNotNone(body["invitation"]["revoked_at"])

        accepted_at, revoked_at, revoked_by = self._row(self.pending.id)
        self.assertIsNone(accepted_at)
        self.assertIsNotNone(revoked_at)
        self.assertEqual(revoked_by, self.admin_a)

    def test_second_revoke_is_refused(self):
        self.revoke_as(self.admin_a, self.pending.id)
        res = self.revoke_as(self.admin_a, self.pending.id)
        self.assertEqual(res.status_code, 409)
        self.assertIn("already been revoked", res.json()["detail"])

    def test_accepted_invitation_cannot_be_revoked(self):
        res = self.revoke_as(self.admin_a, self.accepted.id)
        self.assertEqual(res.status_code, 409)
        self.assertIn("already accepted", res.json()["detail"])
        self.assertIsNone(self._row(self.accepted.id)[1])

    def test_expired_invitation_cannot_be_revoked(self):
        res = self.revoke_as(self.admin_a, self.expired.id)
        self.assertEqual(res.status_code, 409)
        self.assertIn("expired", res.json()["detail"])
        self.assertIsNone(self._row(self.expired.id)[1])

    def test_unknown_invitation_is_404(self):
        self.assertEqual(self.revoke_as(self.admin_a, str(uuid.uuid4())).status_code, 404)

    def test_malformed_id_is_rejected_before_the_database(self):
        self.assertEqual(self.revoke_as(self.admin_a, "not-a-uuid").status_code, 422)

    def test_database_forbids_accepted_and_revoked_together(self):
        with self.assertRaises(psycopg2.errors.CheckViolation):
            run_sql("UPDATE invitations SET revoked_at = NOW() WHERE id = %s", (self.accepted.id,))


class AuthorizationAndIsolationTests(InvitationTestCase):
    def test_other_company_admin_cannot_see_invitations(self):
        a_ids = {r["id"] for r in self.list_as(self.admin_a).json()["invitations"]}
        b_ids = {r["id"] for r in self.list_as(self.admin_b).json()["invitations"]}
        self.assertEqual(b_ids, {self.other_company.id})
        self.assertNotIn(self.other_company.id, a_ids)
        self.assertTrue(a_ids.isdisjoint(b_ids))

    def test_other_company_admin_cannot_revoke_and_learns_nothing(self):
        res = self.revoke_as(self.admin_b, self.pending.id)
        self.assertEqual(res.status_code, 404)  # same answer as for an id that doesn't exist
        self.assertEqual(res.json()["detail"], "Invitation not found.")
        self.assertIsNone(self._row(self.pending.id)[1])
        # ...and the link still works for the invitee
        self.assertEqual(self.client.get("/company/invite/validate", params={"token": self.pending.token}).status_code, 200)

    def test_hr_and_employees_cannot_list_or_revoke(self):
        for user in (self.hr_a, self.employee_a):
            self.assertEqual(self.list_as(user).status_code, 403)
            self.assertEqual(self.revoke_as(user, self.pending.id).status_code, 403)
        self.assertIsNone(self._row(self.pending.id)[1])

    def test_unknown_signed_in_user_is_refused(self):
        self.assertEqual(self.list_as(str(uuid.uuid4())).status_code, 403)

    def test_requests_without_credentials_are_refused(self):
        app = make_app()
        app.dependency_overrides.clear()  # the real bearer-token dependency
        with TestClient(app) as client:
            self.assertIn(client.get("/admin/invitations").status_code, (401, 403))
            self.assertIn(client.post(f"/admin/invitations/{self.pending.id}/revoke").status_code, (401, 403))
        self.assertIsNone(self._row(self.pending.id)[1])

    def test_pending_invite_check_is_scoped_to_the_company(self):
        email = self.other_company.email
        self.assertIsNone(invitation_crud.check_invitation_accepted(email, company_id=self.company_a))
        self.assertIs(invitation_crud.check_invitation_accepted(email, company_id=self.company_b), False)


class InvitationLinkTests(InvitationTestCase):
    def validate(self, token):
        return self.client.get("/company/invite/validate", params={"token": token})

    def signup(self, token, fake):
        with mock.patch.object(Auth_endpoint, "Supabase_admin", fake):
            return self.client.post("/signup/invited", json={"token": token, "password": "s3cure-pass!", "full_name": "New Person"})

    def test_pending_link_validates(self):
        res = self.validate(self.pending.token)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"valid": True, "email": self.pending.email, "role": "employee", "company_id": self.company_a,
                                      # No Google or Microsoft sign-in on this server (SSO_PROVIDERS is empty in tests).
                                      "sso": {"available": False, "required": False}})

    def test_revoked_link_no_longer_validates(self):
        self.revoke_as(self.admin_a, self.pending.id)
        res = self.validate(self.pending.token)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["detail"], "This invitation has been revoked.")

    def test_revoked_link_cannot_register(self):
        self.revoke_as(self.admin_a, self.pending.id)
        fake = FakeSupabaseAdmin()
        res = self.signup(self.pending.token, fake)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["detail"], "This invitation has been revoked.")
        self.assertEqual(fake.created, [], "no auth account may be created for a revoked invitation")
        self.assertEqual(run_sql("SELECT count(*) FROM users WHERE email = %s", (self.pending.email,))[0][0], 0)
        self.assertIsNone(self._row(self.pending.id)[0])

    def test_expired_and_used_links_are_rejected(self):
        self.assertEqual(self.validate(self.expired.token).json()["detail"], "This invitation has expired.")
        self.assertEqual(self.validate(self.accepted.token).json()["detail"], "This invitation has already been used.")
        self.assertEqual(self.validate("made-up-token").json()["detail"], "This invitation link is invalid.")

    def test_pending_link_registers_once(self):
        fake = FakeSupabaseAdmin()
        res = self.signup(self.pending.token, fake)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(fake.created, [self.pending.email])
        user = run_sql("SELECT company_id::text, role, phone FROM users WHERE email = %s", (self.pending.email,))
        self.assertEqual(user, [(self.company_a, "employee", self.pending.phone)])
        self.assertIsNotNone(self._row(self.pending.id)[0])

        statuses = {r["id"]: r["status"] for r in self.list_as(self.admin_a).json()["invitations"]}
        self.assertEqual(statuses[self.pending.id], "accepted")
        self.assertEqual(self.revoke_as(self.admin_a, self.pending.id).status_code, 409)
        self.assertEqual(self.signup(self.pending.token, FakeSupabaseAdmin()).status_code, 400)

    def test_revoke_that_lands_during_signup_wins(self):
        # The admin revokes after the link was checked but before the invitation is claimed.
        fake = FakeSupabaseAdmin(on_create=lambda: invitation_crud.revoke_invitation(self.pending.id, self.company_a, self.admin_a))
        res = self.signup(self.pending.token, fake)
        self.assertEqual(res.status_code, 400)
        self.assertIn("no longer valid", res.json()["detail"])
        self.assertEqual(len(fake.deleted), 1, "the half-created auth account is rolled back")
        self.assertEqual(run_sql("SELECT count(*) FROM users WHERE email = %s", (self.pending.email,))[0][0], 0)
        accepted_at, revoked_at, _ = self._row(self.pending.id)
        self.assertIsNone(accepted_at)
        self.assertIsNotNone(revoked_at)


class ReinviteTests(InvitationTestCase):
    def invite(self, email, phone):
        with mock.patch.object(invitation_feature, "send_invitation_email", return_value=None):
            return self.client.post("/admin/invite", headers=self.as_user(self.admin_a),
                                    json={"email": email, "phone": phone, "role": "employee"})

    def test_same_person_can_be_reinvited_after_revoke(self):
        self.revoke_as(self.admin_a, self.pending.id)
        res = self.invite(self.pending.email, self.pending.phone)
        self.assertEqual(res.status_code, 200, res.text)

        rows = [r for r in self.list_as(self.admin_a).json()["invitations"] if r["email"] == self.pending.email]
        self.assertEqual([r["status"] for r in rows], ["pending", "revoked"], "the revoked invitation stays as history")
        self.assertEqual(self.validate_token_from(res.json()["invite_url"]), 200)
        self.assertEqual(self.client.get("/company/invite/validate", params={"token": self.pending.token}).status_code, 400)

    def test_reinvite_with_corrected_email_reuses_the_phone(self):
        self.revoke_as(self.admin_a, self.pending.id)
        self.assertEqual(self.invite("pending-fixed@newhire.example.com", self.pending.phone).status_code, 200)

    def test_live_invitations_still_reserve_their_phone(self):
        res = self.invite("someone-else@newhire.example.com", self.pending.phone)
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json()["detail"], "This phone number is already used in another invitation.")

    def test_pending_invitation_still_blocks_a_plain_invite(self):
        res = self.invite(self.pending.email, self.pending.phone)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["detail"], "Email exists and invitation was not accepted")

    def validate_token_from(self, invite_url):
        token = invite_url.split("token=", 1)[1]
        return self.client.get("/company/invite/validate", params={"token": token}).status_code


class MemberLimitTests(InvitationTestCase):
    """Free allows 10 members. Acme starts with 3 people and 1 live invitation (the accepted and
    expired ones don't hold a seat)."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(usage_limits, "_ENABLED", True)
        p.start()
        self.addCleanup(p.stop)

    def add_people(self, count):
        for i in range(count):
            self._user(self.company_a, f"Person {i}", f"person{i}@acme.example.com", "employee", f"+5000000{i:02d}")

    def invite(self, email, phone):
        with mock.patch.object(invitation_feature, "send_invitation_email", return_value=None):
            return self.client.post("/admin/invite", headers=self.as_user(self.admin_a),
                                    json={"email": email, "phone": phone, "role": "employee"})

    def signup(self, token, fake):
        with mock.patch.object(Auth_endpoint, "Supabase_admin", fake):
            return self.client.post("/signup/invited", json={"token": token, "password": "s3cure-pass!", "full_name": "New Person"})

    def test_new_companies_start_on_free(self):
        self.assertEqual(run_sql("SELECT plan FROM companies WHERE company_id = %s", (self.company_a,))[0][0], "free")

    def test_invitation_that_would_pass_the_limit_is_refused(self):
        self.add_people(5)  # 8 people + 1 invitation
        self.assertEqual(self.invite("ninth@newhire.example.com", "+300000010").status_code, 200)  # 10th seat
        res = self.invite("eleventh@newhire.example.com", "+300000011")
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"]["code"], "member_limit")
        self.assertEqual(run_sql("SELECT count(*) FROM invitations WHERE email = 'eleventh@newhire.example.com'")[0][0], 0)

    def test_revoking_an_invitation_frees_its_seat(self):
        self.add_people(6)  # 9 people + 1 invitation: full
        self.assertEqual(self.invite("new@newhire.example.com", "+300000010").status_code, 403)
        self.revoke_as(self.admin_a, self.pending.id)
        self.assertEqual(self.invite("new@newhire.example.com", "+300000010").status_code, 200)

    def test_a_bigger_plan_allows_more(self):
        self.add_people(6)
        run_sql("UPDATE companies SET plan = 'pro' WHERE company_id = %s", (self.company_a,))
        self.assertEqual(self.invite("new@newhire.example.com", "+300000010").status_code, 200)

    def test_other_companies_seats_are_not_counted(self):
        self.add_people(6)  # Acme is full
        with mock.patch.object(invitation_feature, "send_invitation_email", return_value=None):
            res = self.client.post("/admin/invite", headers=self.as_user(self.admin_b),
                                   json={"email": "new@globex.example.org", "phone": "+400000010", "role": "employee"})
        self.assertEqual(res.status_code, 200, res.text)

    def test_full_workspace_refuses_a_signup_before_creating_an_account(self):
        self.add_people(7)  # 10 people: the pending invitation can no longer be used
        fake = FakeSupabaseAdmin()
        res = self.signup(self.pending.token, fake)
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"]["code"], "workspace_full")
        self.assertEqual(fake.created, [])
        self.assertIsNone(self._row(self.pending.id)[0], "the invitation stays pending")

    def test_signup_with_a_free_seat_still_works(self):
        self.add_people(6)  # 9 people
        res = self.signup(self.pending.token, FakeSupabaseAdmin())
        self.assertEqual(res.status_code, 200, res.text)


class MigrationTests(InvitationTestCase):
    def test_migration_is_idempotent_and_keeps_existing_rows(self):
        before = run_sql("SELECT count(*) FROM invitations")[0][0]
        apply_migration()
        apply_migration()
        self.assertEqual(run_sql("SELECT count(*) FROM invitations")[0][0], before)
        index = run_sql("SELECT indexdef FROM pg_indexes WHERE indexname = 'invitations_phone_key'")[0][0]
        self.assertIn("WHERE (revoked_at IS NULL)", index)


if __name__ == "__main__":
    unittest.main()
