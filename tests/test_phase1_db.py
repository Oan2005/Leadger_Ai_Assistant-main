"""Phase 1 remediation: checks that need real PostgreSQL constraints and queries.

Same disposable database as tests/test_invitations.py (see its docstring):

    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \
        python -m unittest tests.test_phase1_db -v

Covers cross-company user deletion end to end (real require_admin role check, real SQL) and
case-insensitive namespace uniqueness (migration 004 plus the signup endpoint).
"""
import unittest
import uuid
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)
from tests.test_invitations import (  # noqa: E402  (raises SkipTest without TEST_DATABASE_URL)
    FakeSupabaseAdmin, InvitationTestCase, fake_current_user, run_sql,
)

import psycopg2  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import Auth_endpoint  # noqa: E402
from app.auth.user_auth import get_current_user  # noqa: E402
from app.database.crud import company_crud, users_crud  # noqa: E402
from app.routes import users_route  # noqa: E402


class FakeServiceRoleClient:
    """Supabase_admin as users_crud uses it: delete an auth user (cascades to `users`) and
    delete invitations through the table API, both applied to the test database."""

    def __init__(self):
        self.deleted = []
        self.auth = SimpleNamespace(admin=SimpleNamespace(delete_user=self._delete_user))

    def _delete_user(self, user_id):
        run_sql("DELETE FROM auth.users WHERE id = %s", (user_id,))
        self.deleted.append(user_id)

    def table(self, name):
        assert name == "invitations"
        filters = {}

        class Query:
            def delete(self):
                return self

            def eq(self, column, value):
                filters[column] = value
                return self

            def execute(self):
                run_sql("DELETE FROM invitations WHERE email = %s AND company_id = %s",
                        (filters["email"], filters["company_id"]))

        return Query()


class Phase1DbTestCase(InvitationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # delete_company (signup rollback) clears these too; only their keys matter here.
        for ddl in (
            "documents (document_id uuid, company_id uuid)",
            "conversations (conversation_id uuid, company_id uuid)",
            "conversation_analysis (conversation_id uuid)",
            "conversation_documents (conversation_id uuid, document_id uuid)",
        ):
            run_sql(f"CREATE TABLE IF NOT EXISTS {ddl}")
        app = FastAPI()
        app.include_router(users_route.users_route)
        app.include_router(Auth_endpoint.auth_router)
        app.dependency_overrides[get_current_user] = fake_current_user
        cls.client = TestClient(app)

    def user_exists(self, user_id):
        return bool(run_sql("SELECT 1 FROM users WHERE user_id = %s", (user_id,)))


class CrossCompanyDeletionTests(Phase1DbTestCase):
    def setUp(self):
        super().setUp()
        self.service = FakeServiceRoleClient()
        p = mock.patch.object(users_crud, "Supabase_admin", self.service)
        p.start()
        self.addCleanup(p.stop)

    def delete_as(self, caller, target):
        return self.client.delete(f"/company/users/{target}", headers=self.as_user(caller))

    def test_admin_removes_a_member_of_their_own_company(self):
        erin = "erin@acme.example.com"
        own = self._invite(self.company_a, self.admin_a, erin, "+500000001")
        other = self._invite(self.company_b, self.admin_b, erin, "+500000002")

        res = self.delete_as(self.admin_a, self.employee_a)

        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["success"])
        self.assertFalse(self.user_exists(self.employee_a))
        self.assertEqual(self.service.deleted, [self.employee_a])
        remaining = {r[0] for r in run_sql("SELECT id::text FROM invitations WHERE email = %s", (erin,))}
        self.assertEqual(remaining, {other.id})  # only the own company's invitation is cleaned up
        self.assertNotIn(own.id, remaining)

    def test_admin_cannot_remove_a_member_of_another_company(self):
        res = self.delete_as(self.admin_b, self.employee_a)

        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.json()["detail"], "User not found")
        self.assertTrue(self.user_exists(self.employee_a))
        self.assertEqual(self.service.deleted, [])

    def test_other_companys_member_is_indistinguishable_from_a_missing_one(self):
        cross = self.delete_as(self.admin_b, self.employee_a)
        missing = self.delete_as(self.admin_b, str(uuid.uuid4()))
        self.assertEqual((cross.status_code, cross.json()), (missing.status_code, missing.json()))

    def test_admin_cannot_remove_themselves(self):
        res = self.delete_as(self.admin_a, self.admin_a)
        self.assertEqual(res.status_code, 400)
        self.assertTrue(self.user_exists(self.admin_a))

    def test_non_admins_are_refused(self):
        res = self.delete_as(self.hr_a, self.employee_a)
        self.assertEqual(res.status_code, 403)
        self.assertTrue(self.user_exists(self.employee_a))


class NamespaceUniquenessDbTests(Phase1DbTestCase):
    """Fixture companies have the namespaces "acme" and "globex"."""

    def setUp(self):
        super().setUp()
        self.auth_admin = FakeSupabaseAdmin()
        self.anon = mock.MagicMock()
        self.anon.auth.sign_up.side_effect = self._sign_up
        self.create_namespace = mock.MagicMock(return_value=True)
        for name, value in (("Supabase_admin", self.auth_admin), ("session_auth_client", lambda: self.anon.auth),
                            ("create_namespace", self.create_namespace)):
            p = mock.patch.object(Auth_endpoint, name, value)
            p.start()
            self.addCleanup(p.stop)

    def _sign_up(self, attrs):
        user_id = str(uuid.uuid4())
        run_sql("INSERT INTO auth.users (id, email) VALUES (%s, %s)", (user_id, attrs["email"]))
        return SimpleNamespace(user=SimpleNamespace(id=user_id))

    def sign_up(self, namespace, email="founder@newco.example.com"):
        return self.client.post("/signup", json={
            "company_name": "NewCo", "full_name": "Nora Founder", "email": email,
            "password": "a-long-password", "namespace": namespace, "phone": "+600000001",
        })

    def company_count(self):
        return run_sql("SELECT COUNT(*) FROM companies")[0][0]

    def test_database_rejects_a_namespace_that_differs_only_by_case(self):
        with self.assertRaises(psycopg2.errors.UniqueViolation) as ctx:
            run_sql("INSERT INTO companies (company_name, namespace) VALUES ('Impostor', 'ACME')")
        self.assertEqual(ctx.exception.diag.constraint_name, "companies_namespace_lower_key")

    def test_signup_with_a_case_variant_is_refused_and_rolled_back(self):
        res = self.sign_up("ACME")

        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json()["detail"], "Namespace already exists. Choose another one.")
        self.assertEqual(self.company_count(), 2)
        self.assertEqual(len(self.auth_admin.deleted), 1)  # the new auth account was removed again
        self.create_namespace.assert_not_called()  # never touched Pinecone

    def test_signup_stores_and_uses_the_lowercase_namespace(self):
        res = self.sign_up("  NewCo ")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["data"]["namespace"], "newco")
        self.assertEqual(run_sql("SELECT namespace FROM companies WHERE company_name = 'NewCo'"), [("newco",)])
        self.create_namespace.assert_called_once_with("newco")

    def test_signup_when_pinecone_already_has_the_namespace_is_refused_and_rolled_back(self):
        # The namespace exists in Pinecone but no company owns it (left over from an old workspace).
        self.create_namespace.return_value = False
        with mock.patch.object(company_crud, "index") as pinecone_index:
            res = self.sign_up("orphaned")

        self.assertEqual(res.status_code, 409)
        # The company row is really gone (it used to survive, blocked by the admin's users row)...
        self.assertEqual(self.company_count(), 2)
        self.assertEqual(run_sql("SELECT COUNT(*) FROM companies WHERE namespace = 'orphaned'"), [(0,)])
        self.assertEqual(len(self.auth_admin.deleted), 1)
        # ...and the rollback never wipes a namespace this signup didn't create.
        pinecone_index.delete_namespace.assert_not_called()


if __name__ == "__main__":
    unittest.main()
