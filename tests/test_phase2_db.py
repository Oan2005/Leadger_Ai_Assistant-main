"""Phase 2: authentication and per-request user context against real PostgreSQL.

Same disposable database as tests/test_invitations.py:

    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \
        python -m unittest tests.test_phase2_db -v

Tokens are real ES256 JWTs signed with a test key; everything after the signature check (the
session, the user, the company) is real SQL on the test schema, which mirrors production's
auth.users / auth.sessions / users / companies.
"""
import time
import unittest
import uuid
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)
from tests.test_invitations import InvitationTestCase, run_sql  # noqa: E402  (SkipTest without TEST_DATABASE_URL)

import jwt  # noqa: E402
from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from jwt.algorithms import ECAlgorithm  # noqa: E402

from app.auth import Auth_endpoint, token_verifier, user_auth  # noqa: E402
from app.database import db_connection  # noqa: E402
from app.database.crud import session_crud, users_crud  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402
from app.routes import users_route  # noqa: E402
from app.routes.invitations_route import invitations_route  # noqa: E402
from types import SimpleNamespace  # noqa: E402

KEY = ec.generate_private_key(ec.SECP256R1())
JWK = {**ECAlgorithm.to_jwk(KEY.public_key(), as_dict=True), "kid": "test-key", "alg": "ES256", "use": "sig"}


def access_token(user_id, session_id):
    now = int(time.time())
    return jwt.encode({"iss": token_verifier.ISSUER, "aud": "authenticated", "sub": user_id, "session_id": session_id,
                       "role": "authenticated", "iat": now, "exp": now + 3600}, KEY, algorithm="ES256",
                      headers={"kid": "test-key"})


class AuthDbTestCase(InvitationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        app = FastAPI()
        app.include_router(Auth_endpoint.auth_router)
        app.include_router(users_route.users_route)

        @app.get("/whoami")
        def whoami(user=Depends(user_auth.get_current_user)):
            return {"id": user.id}

        cls.client = TestClient(app)  # real get_current_user: no dependency overrides

    def setUp(self):
        super().setUp()
        p = mock.patch.object(token_verifier, "_jwks", token_verifier.JWKSCache(fetch=lambda: {"keys": [JWK]}))
        p.start()
        self.addCleanup(p.stop)

    def session_for(self, user_id, **columns):
        sid = str(uuid.uuid4())
        run_sql("INSERT INTO auth.sessions (id, user_id, not_after) VALUES (%s, %s, %s)",
                (sid, user_id, columns.get("not_after")))
        return sid

    def bearer(self, user_id, session_id=None):
        return {"Authorization": f"Bearer {access_token(user_id, session_id or self.session_for(user_id))}"}


class SessionValidityTests(AuthDbTestCase):
    def whoami(self, headers):
        return self.client.get("/whoami", headers=headers)

    def test_active_session(self):
        res = self.whoami(self.bearer(self.employee_a))
        self.assertEqual((res.status_code, res.json()), (200, {"id": self.employee_a}))

    def test_logout_takes_effect_immediately(self):
        headers = self.bearer(self.employee_a)
        self.assertEqual(self.whoami(headers).status_code, 200)

        def supabase_logout(jwt_token, scope):  # what Supabase does for scope=global
            sub = jwt.decode(jwt_token, options={"verify_signature": False})["sub"]
            run_sql("DELETE FROM auth.sessions WHERE user_id = %s", (sub,))

        with mock.patch.object(Auth_endpoint.Supabase_client.auth.admin, "sign_out", side_effect=supabase_logout):
            self.assertEqual(self.client.post("/logout", headers=headers).status_code, 200)
        self.assertEqual(self.whoami(headers).status_code, 401)  # same, still-unexpired token

    def test_deleted_user_is_rejected_immediately(self):
        headers = self.bearer(self.employee_a)
        run_sql("DELETE FROM auth.users WHERE id = %s", (self.employee_a,))  # cascades to sessions and users
        self.assertEqual(self.whoami(headers).status_code, 401)

    def test_soft_deleted_or_banned_user_is_rejected(self):
        for column, value in (("deleted_at", "NOW()"), ("banned_until", "NOW() + INTERVAL '1 day'")):
            with self.subTest(column=column):
                headers = self.bearer(self.hr_a)
                run_sql(f"UPDATE auth.users SET {column} = {value} WHERE id = %s", (self.hr_a,))
                self.assertEqual(self.whoami(headers).status_code, 401)
                run_sql(f"UPDATE auth.users SET {column} = NULL WHERE id = %s", (self.hr_a,))

    def test_expired_ban_no_longer_blocks(self):
        headers = self.bearer(self.hr_a)
        run_sql("UPDATE auth.users SET banned_until = NOW() - INTERVAL '1 day' WHERE id = %s", (self.hr_a,))
        self.assertEqual(self.whoami(headers).status_code, 200)

    def test_session_past_its_not_after_is_rejected(self):
        sid = self.session_for(self.employee_a)
        run_sql("UPDATE auth.sessions SET not_after = NOW() - INTERVAL '1 minute' WHERE id = %s", (sid,))
        self.assertEqual(self.whoami(self.bearer(self.employee_a, sid)).status_code, 401)

    def test_another_users_session_id_is_rejected(self):
        someone_elses = self.session_for(self.admin_b)
        self.assertEqual(self.whoami(self.bearer(self.employee_a, someone_elses)).status_code, 401)

    def test_unknown_session_is_rejected(self):
        self.assertEqual(self.whoami(self.bearer(self.employee_a, str(uuid.uuid4()))).status_code, 401)


class CountBorrows:
    """Counts pooled connections borrowed and the round trips they cost (autocommit: 1 statement;
    otherwise BEGIN + statement + COMMIT)."""

    def __enter__(self):
        self.borrows, self.round_trips = 0, 0
        original = db_connection._PooledConnection.__enter__

        def counting(conn_self):
            self.borrows += 1
            self.round_trips += 1 if conn_self._autocommit else 3
            return original(conn_self)

        self._patch = mock.patch.object(db_connection._PooledConnection, "__enter__", counting)
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()


class RequestContextTests(AuthDbTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        app = cls.client.app
        app.include_router(invitations_route)

        @app.get("/hr-or-admin")
        def hr_or_admin(user=Depends(user_auth.require_hr_admin)):
            return {"ok": True}

    def context_of(self, user_id):
        return session_crud.load_request_context(user_id, self.session_for(user_id))

    def test_profile_is_exactly_what_get_user_by_id_returns(self):
        for user_id in (self.admin_a, self.hr_a, self.employee_a, self.admin_b):
            with self.subTest(user=user_id):
                self.assertEqual(self.context_of(user_id)["profile"], users_crud.get_user_by_id(user_id))

    def test_every_user_only_ever_sees_their_own_company(self):
        expected = {self.admin_a: (self.company_a, "acme"), self.hr_a: (self.company_a, "acme"),
                    self.employee_a: (self.company_a, "acme"), self.admin_b: (self.company_b, "globex")}
        for user_id, (company, namespace) in expected.items():
            with self.subTest(user=user_id):
                context = self.context_of(user_id)
                self.assertEqual((str(context["profile"]["company_id"]), context["namespace"]), (company, namespace))
                self.assertEqual(context["profile"]["user_id"], user_id)

    def test_a_session_of_another_company_returns_nothing(self):
        other = self.session_for(self.admin_b)
        self.assertIsNone(session_crud.load_request_context(self.employee_a, other))
        self.assertIsNone(session_crud.load_request_context(self.admin_b, self.session_for(self.employee_a)))

    def test_auth_user_without_a_profile_behaves_as_before(self):
        orphan = str(uuid.uuid4())
        run_sql("INSERT INTO auth.users (id, email) VALUES (%s, 'orphan@nowhere.example.com')", (orphan,))
        self.assertEqual(self.context_of(orphan), {"profile": None, "namespace": None, "plan": None, "sso_required": False})
        res = self.client.post("/company/users/me", headers=self.bearer(orphan))
        self.assertEqual((res.status_code, res.json()), (200, None))  # get_user_by_id -> None, as before
        self.assertEqual(self.client.get("/admin/invitations", headers=self.bearer(orphan)).status_code, 403)

    def test_guards_use_the_current_role(self):
        self.assertEqual(self.client.get("/admin/invitations", headers=self.bearer(self.admin_a)).status_code, 200)
        self.assertEqual(self.client.get("/admin/invitations", headers=self.bearer(self.hr_a)).status_code, 403)
        self.assertEqual(self.client.get("/admin/invitations", headers=self.bearer(self.employee_a)).status_code, 403)
        self.assertEqual(self.client.get("/hr-or-admin", headers=self.bearer(self.hr_a)).status_code, 200)
        self.assertEqual(self.client.get("/hr-or-admin", headers=self.bearer(self.employee_a)).status_code, 403)

    def test_a_role_change_applies_to_the_very_next_request(self):
        headers = self.bearer(self.admin_a)  # one token, reused: nothing is cached across requests
        self.assertEqual(self.client.get("/admin/invitations", headers=headers).status_code, 200)
        run_sql("UPDATE users SET role = 'employee' WHERE user_id = %s", (self.admin_a,))
        self.assertEqual(self.client.get("/admin/invitations", headers=headers).status_code, 403)
        run_sql("UPDATE users SET role = 'admin' WHERE user_id = %s", (self.admin_a,))
        self.assertEqual(self.client.get("/admin/invitations", headers=headers).status_code, 200)

    def test_moving_a_user_to_another_company_applies_to_the_very_next_request(self):
        headers = self.bearer(self.admin_a)
        ids = lambda: {r["id"] for r in self.client.get("/admin/invitations", headers=headers).json()["invitations"]}  # noqa: E731
        self.assertIn(self.pending.id, ids())
        run_sql("UPDATE users SET company_id = %s WHERE user_id = %s", (self.company_b, self.admin_a))
        self.assertEqual(ids(), {self.other_company.id})

    def test_admin_request_needs_two_round_trips_instead_of_five(self):
        headers = self.bearer(self.admin_a)
        with CountBorrows() as count:
            self.assertEqual(self.client.get("/admin/invitations", headers=headers).status_code, 200)
        # context (session + profile + company) and the list itself, both single statements.
        # Before: get_user_role (BEGIN/SELECT/COMMIT) + get_user_by_id + the list = 5 round trips.
        self.assertEqual((count.borrows, count.round_trips), (2, 2))

    def test_chat_retrieval_needs_no_database_lookup(self):
        user = user_auth.get_current_user(SimpleNamespace(credentials=access_token(self.admin_b, self.session_for(self.admin_b))))
        seen = {}

        def fake_query(employee_question, top_k, employee_namespace, query_vector, access):
            seen["namespace"], seen["access"] = employee_namespace, access
            return []

        with mock.patch.object(chat.retrieval, "pinecone_query", fake_query), \
                mock.patch.object(chat.encoder_model, "encode", return_value=[0.0] * 4), CountBorrows() as count:
            company_id, user_id, docs, _, _, _ = chat._retrieve("How many leave days?", user)
        self.assertEqual(count.borrows, 0)  # was 2: get_user_by_id + get_namespace_by_company_id
        self.assertEqual((str(company_id), user_id, seen["namespace"]), (self.company_b, self.admin_b, "globex"))
        self.assertIsNone(seen["access"])  # admins search every document (department documents)


if __name__ == "__main__":
    unittest.main()
