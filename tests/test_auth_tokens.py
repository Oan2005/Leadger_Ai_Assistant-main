"""O2: local access-token verification and the stateless Supabase clients. No database or network.

    python -m unittest tests.test_auth_tokens -v

Tokens are signed with locally generated ES256 keys, served through a fake JWKS endpoint.
Database-backed session checks (logout, deleted and banned users) are in tests/test_phase2_db.py.
"""
import json
import logging
import threading
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

import httpx  # noqa: E402
import jwt  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from jwt.algorithms import ECAlgorithm  # noqa: E402

from app.auth import Auth_endpoint, token_verifier as tv, user_auth  # noqa: E402
from app.supabase_client_package import supabase_connection as sc  # noqa: E402


def new_key():
    return ec.generate_private_key(ec.SECP256R1())


def jwk_of(key, kid):
    entry = ECAlgorithm.to_jwk(key.public_key(), as_dict=True)
    entry.update(kid=kid, alg="ES256", use="sig")
    return entry


KEY_A, KEY_B, ATTACKER = new_key(), new_key(), new_key()


class FakeJWKS:
    """The JWKS endpoint: published keys can change (rotation); counts fetches; can be down."""

    def __init__(self, *entries):
        self.entries, self.fetches, self.down = list(entries), 0, False

    def __call__(self):
        self.fetches += 1
        if self.down:
            raise httpx.ConnectError("jwks unreachable")
        return {"keys": list(self.entries)}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def claims(**overrides):
    now = int(time.time())
    base = {"iss": tv.ISSUER, "aud": "authenticated", "sub": str(uuid.uuid4()), "session_id": str(uuid.uuid4()),
            "role": "authenticated", "email": "erin@acme.example.com", "iat": now, "exp": now + 3600,
            "is_anonymous": False}
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not None}


def token(key=KEY_A, kid="key-a", alg="ES256", **overrides):
    return jwt.encode(claims(**overrides), key, algorithm=alg, headers={"kid": kid} if kid else None)


class TokenVerifierTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = FakeJWKS(jwk_of(KEY_A, "key-a"))
        self.clock = Clock()
        self.jwks = tv.JWKSCache(fetch=self.endpoint, clock=self.clock)
        # Any fallback to Supabase is explicit in the tests that expect it.
        self.remote = mock.patch.object(tv.Supabase_client.auth, "get_user",
                                        side_effect=AssertionError("unexpected remote verification"))
        self.remote_mock = self.remote.start()
        self.addCleanup(self.remote.stop)

    def verify(self, tok):
        return tv.verify_access_token(tok, jwks=self.jwks)

    def assertRejected(self, tok):
        with self.assertRaises(tv.InvalidToken):
            self.verify(tok)

    def test_valid_token_is_verified_locally(self):
        c = claims()
        result = self.verify(jwt.encode(c, KEY_A, algorithm="ES256", headers={"kid": "key-a"}))
        self.assertEqual((result.user_id, result.session_id, result.verified_locally), (c["sub"], c["session_id"], True))
        self.remote_mock.assert_not_called()

    def test_keys_are_cached_between_requests(self):
        for _ in range(5):
            self.verify(token())
        self.assertEqual(self.endpoint.fetches, 1)

    def test_expired_token(self):
        self.assertRejected(token(exp=int(time.time()) - 120))

    def test_small_clock_skew_is_tolerated(self):
        self.verify(token(exp=int(time.time()) - 5))

    def test_not_yet_valid_token(self):
        self.assertRejected(token(nbf=int(time.time()) + 600))
        self.assertRejected(token(iat=int(time.time()) + 600))

    def test_wrong_audience_or_issuer(self):
        self.assertRejected(token(aud="anon"))
        self.assertRejected(token(iss="https://another-project.supabase.co/auth/v1"))

    def test_signature_from_another_key_with_a_published_kid(self):
        self.assertRejected(token(key=ATTACKER, kid="key-a"))

    def test_tampered_payload(self):
        header, payload, signature = token().split(".")
        forged = jwt.utils.base64url_encode(json.dumps(claims(role="authenticated", sub=str(uuid.uuid4()))).encode()).decode()
        self.assertRejected(f"{header}.{forged}.{signature}")

    def test_required_claims(self):
        for missing in ("session_id", "sub", "exp", "iat", "role"):
            with self.subTest(missing=missing):
                self.assertRejected(token(**{missing: None}))

    def test_only_signed_in_users(self):
        self.assertRejected(token(role="anon"))
        self.assertRejected(token(role="service_role"))
        self.assertRejected(token(is_anonymous=True))
        self.assertRejected(token(sub="not-a-uuid"))

    def test_algorithm_comes_from_the_key_not_the_token(self):
        # A header claiming RS256 for an EC key ID must not be accepted.
        header = jwt.utils.base64url_encode(json.dumps({"alg": "RS256", "kid": "key-a", "typ": "JWT"}).encode()).decode()
        _, payload, signature = token().split(".")
        self.assertRejected(f"{header}.{payload}.{signature}")

    def test_unsigned_and_symmetric_tokens_go_to_supabase(self):
        self.remote_mock.side_effect = RuntimeError("invalid JWT")
        self.assertRejected(jwt.encode(claims(), None, algorithm="none"))
        self.assertRejected(jwt.encode(claims(), "guessed-secret", algorithm="HS256"))
        self.assertEqual(self.remote_mock.call_count, 2)

    def test_symmetric_token_accepted_by_supabase(self):
        c = claims()
        self.remote_mock.side_effect = None
        self.remote_mock.return_value = SimpleNamespace(user=SimpleNamespace(id=c["sub"]))
        result = self.verify(jwt.encode(c, "project-secret", algorithm="HS256"))
        self.assertEqual((result.user_id, result.verified_locally), (c["sub"], False))

    def test_key_rotation_picks_up_the_new_key(self):
        self.verify(token())
        self.endpoint.entries.append(jwk_of(KEY_B, "key-b"))  # Supabase rotated to a new key
        self.clock.now += tv.JWKS_MIN_REFRESH_SECONDS
        result = self.verify(token(key=KEY_B, kid="key-b"))
        self.assertTrue(result.verified_locally)
        self.assertEqual(self.endpoint.fetches, 2)

    def test_unknown_key_ids_cannot_force_a_key_fetch_per_request(self):
        self.verify(token())
        self.remote_mock.side_effect = RuntimeError("invalid JWT")
        for _ in range(20):
            self.assertRejected(token(key=ATTACKER, kid=str(uuid.uuid4())))
        self.assertEqual(self.endpoint.fetches, 1)  # within the refresh interval: no refetch at all
        self.assertEqual(self.remote_mock.call_count, 20)  # each one is checked by Supabase instead

    def test_keys_endpoint_down_falls_back_to_supabase(self):
        self.endpoint.down = True
        c = claims()
        self.remote_mock.side_effect = None
        self.remote_mock.return_value = SimpleNamespace(user=SimpleNamespace(id=c["sub"]))
        with self.assertLogs(tv.logger, "WARNING"):
            result = self.verify(jwt.encode(c, KEY_A, algorithm="ES256", headers={"kid": "key-a"}))
        self.assertFalse(result.verified_locally)

    def test_keys_endpoint_outage_keeps_the_cached_keys(self):
        self.verify(token())
        self.endpoint.down = True
        self.clock.now += tv.JWKS_TTL_SECONDS + 1
        with self.assertLogs(tv.logger, "WARNING"):
            self.assertTrue(self.verify(token()).verified_locally)

    def test_supabase_subject_must_match_the_token(self):
        self.remote_mock.side_effect = None
        self.remote_mock.return_value = SimpleNamespace(user=SimpleNamespace(id=str(uuid.uuid4())))
        self.assertRejected(jwt.encode(claims(), "project-secret", algorithm="HS256"))


class RecordingHandler(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.text = []

    def emit(self, record):
        self.text.append(self.format(record) + (record.exc_text or ""))


class CurrentUserDependencyTests(unittest.TestCase):
    def setUp(self):
        self.jwks = tv.JWKSCache(fetch=FakeJWKS(jwk_of(KEY_A, "key-a")))
        self.active = mock.MagicMock(return_value={"profile": None, "namespace": None})
        for target, name, value in ((tv, "_jwks", self.jwks), (user_auth, "load_request_context", self.active)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        app = FastAPI()

        @app.get("/whoami")
        def whoami(user=Depends(user_auth.get_current_user)):
            return {"id": user.id}

        self.client = TestClient(app)

    def call(self, tok):
        return self.client.get("/whoami", headers={"Authorization": f"Bearer {tok}"})

    def test_valid_token_with_an_active_session(self):
        c = claims()
        res = self.call(jwt.encode(c, KEY_A, algorithm="ES256", headers={"kid": "key-a"}))
        self.assertEqual((res.status_code, res.json()), (200, {"id": c["sub"]}))
        self.active.assert_called_once_with(c["sub"], c["session_id"])

    def test_ended_session_is_rejected_even_with_a_valid_signature(self):
        self.active.return_value = None  # session ended
        self.assertEqual(self.call(token()).status_code, 401)

    def test_invalid_token_never_reaches_the_database(self):
        self.assertEqual(self.call(token(key=ATTACKER)).status_code, 401)
        self.active.assert_not_called()

    def test_database_outage_is_a_503_not_a_logout(self):
        self.active.side_effect = RuntimeError("db down")
        self.assertEqual(self.call(token()).status_code, 503)

    def test_tokens_are_never_logged(self):
        handler = RecordingHandler()
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.removeHandler, handler)
        self.addCleanup(root.setLevel, old_level)

        secrets = [token(key=ATTACKER), token(exp=int(time.time()) - 999), token()]
        self.call(secrets[0])
        self.call(secrets[1])
        self.active.return_value = None  # session ended
        self.call(secrets[2])
        refresh_secret = "refresh-" + uuid.uuid4().hex
        with mock.patch.object(Auth_endpoint, "session_auth_client", side_effect=RuntimeError("refresh failed")):
            TestClient(Auth_endpoint_app()).post("/refresh_token", json={"refresh_token": refresh_secret})

        logged = "\n".join(handler.text)
        self.assertTrue(logged)  # rejections were logged...
        for secret in secrets + [refresh_secret]:
            for part in secret.split("."):
                self.assertNotIn(part, logged)  # ...without any part of a token


def Auth_endpoint_app():
    app = FastAPI()
    app.include_router(Auth_endpoint.auth_router)
    return app


class StatelessSupabaseClientTests(unittest.TestCase):
    SESSION_CALLS = ("sign_in_with_password", "sign_up", "refresh_session", "set_session", "sign_out",
                     "exchange_code_for_session", "verify_otp", "sign_in_with_otp", "_save_session",
                     "_call_refresh_token")

    def test_shared_clients_refuse_every_session_creating_call(self):
        for client in (sc.Supabase_client, sc.Supabase_admin):
            for name in self.SESSION_CALLS:
                with self.subTest(method=name), self.assertRaises(sc.SharedClientSessionError):
                    getattr(client.auth, name)({})

    def test_stateless_calls_stay_available(self):
        for client in (sc.Supabase_client, sc.Supabase_admin):
            self.assertEqual(client.auth.get_user.__name__, "get_user")
            self.assertEqual(client.auth.admin.sign_out.__name__, "sign_out")

    def test_each_session_client_is_new_and_stateless(self):
        a, b = sc.session_auth_client(), sc.session_auth_client()
        self.assertIsNot(a, b)
        self.assertIsNot(a._http_client, b._http_client)  # separate cookie jars
        for c in (a, b):
            self.assertFalse(c._auto_refresh_token)
            self.assertFalse(c._persist_session)
            self.assertEqual(c._headers, sc._AUTH_HEADERS)
            self.assertIsNot(c._headers, sc._AUTH_HEADERS)


def gotrue_session(user_id, access, refresh):
    now = int(time.time())
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer", "expires_in": 3600,
            "expires_at": now + 3600,
            "user": {"id": user_id, "aud": "authenticated", "role": "authenticated", "email": f"{user_id[:8]}@x.example",
                     "app_metadata": {}, "user_metadata": {}, "created_at": "2026-01-01T00:00:00Z"}}


class SessionIsolationTests(unittest.TestCase):
    """Sign-ins and refreshes for different users, also concurrently, through the real endpoints and
    the real per-call clients; only the Supabase HTTP API is faked."""

    def setUp(self):
        self.calls = []

        def gotrue(request):
            body = json.loads(request.content or b"{}")
            self.calls.append((request.url.params.get("grant_type"), body))
            if request.url.params.get("grant_type") == "password":
                uid = body["email"].split("@")[0]
            else:
                uid = body["refresh_token"].split(":")[1]
            time.sleep(0.05)  # overlap concurrent sign-ins
            return httpx.Response(200, json=gotrue_session(uid, f"access:{uid}", f"refresh:{uid}"))

        p = mock.patch.object(sc, "_auth_transport", httpx.MockTransport(gotrue))
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(Auth_endpoint, "get_user_by_id",
                              side_effect=lambda uid: {"user_id": uid, "full_name": "User " + uid[:4]})
        q.start()
        self.addCleanup(q.stop)
        self.client = TestClient(Auth_endpoint_app())
        self.headers_before = [dict(c.auth._headers) for c in (sc.Supabase_client, sc.Supabase_admin)]

    def assertSharedClientsUntouched(self):
        for client, before in zip((sc.Supabase_client, sc.Supabase_admin), self.headers_before):
            self.assertEqual(client.auth._headers, before)
            self.assertIsNone(client.auth._in_memory_session)

    def test_concurrent_sign_ins_each_get_their_own_session(self):
        users = [str(uuid.uuid4()) for _ in range(6)]
        results = {}

        def sign_in(uid):
            res = self.client.post("/signin", json={"email": f"{uid}@acme.example.com", "password": "pw"})
            results[uid] = res.json()

        threads = [threading.Thread(target=sign_in, args=(u,)) for u in users]
        [t.start() for t in threads]
        [t.join() for t in threads]
        for uid in users:
            self.assertEqual(results[uid]["user_id"], uid)
            self.assertEqual(results[uid]["access_token"], f"access:{uid}")
            self.assertEqual(results[uid]["refresh_token"], f"refresh:{uid}")
        self.assertSharedClientsUntouched()

    def test_refresh_returns_the_callers_new_tokens(self):
        uid = str(uuid.uuid4())
        res = self.client.post("/refresh_token", json={"refresh_token": f"refresh:{uid}"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["access_token"], f"access:{uid}")
        self.assertSharedClientsUntouched()


if __name__ == "__main__":
    unittest.main()
