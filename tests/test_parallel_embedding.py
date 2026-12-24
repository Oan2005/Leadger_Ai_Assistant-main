"""O5: the question is embedded while the session/context query runs. No database or network.

    python -m unittest tests.test_parallel_embedding -v
"""
import threading
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)
from tests.test_auth_tokens import ATTACKER, KEY_A, FakeJWKS, claims, jwk_of, token  # noqa: E402

import jwt  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import token_verifier as tv, user_auth  # noqa: E402
from app.RAG.vector_database.llm_response import LLM as chat_llm  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402
from tests.test_phase1_unit import FakeStream  # noqa: E402

DOCS = [{"text": "Annual leave is 21 days.", "document_id": "doc-1", "chunk_index": 0, "retrieval_score": 0.9}]
CONTEXT = {"profile": {"user_id": "u", "company_id": "company-a", "full_name": "Erin", "email": "e@a.example.com",
                       "role": "employee", "phone": None}, "namespace": "acme"}
STEP = 0.4


class Timeline:
    def __init__(self):
        self.events, self.lock = {}, threading.Lock()

    def mark(self, name):
        with self.lock:
            self.events[name] = time.perf_counter()


class ParallelEmbeddingTests(unittest.TestCase):
    def setUp(self):
        self.timeline = Timeline()
        self.encoded = []

        def slow_context(user_id, session_id):
            self.timeline.mark("context_start")
            time.sleep(STEP)
            self.timeline.mark("context_end")
            return {**CONTEXT, "profile": {**CONTEXT["profile"], "user_id": user_id}}

        def slow_encode(text):
            self.timeline.mark("embed_start")
            self.encoded.append((text, threading.current_thread().name))
            time.sleep(STEP)
            self.timeline.mark("embed_end")
            return [0.1, 0.2, 0.3]

        self.queries = []
        patches = [
            mock.patch.object(tv, "_jwks", tv.JWKSCache(fetch=FakeJWKS(jwk_of(KEY_A, "key-a")))),
            mock.patch.object(user_auth, "load_request_context", side_effect=slow_context),
            mock.patch.object(chat.encoder_model, "encode", side_effect=slow_encode),
            mock.patch.object(chat.retrieval, "pinecone_query",
                              side_effect=lambda **kw: self.queries.append(kw) or DOCS),
            mock.patch.object(chat.response_cache, "prepare", return_value=None),
            mock.patch.object(chat.document_access, "for_person", return_value=None),
            mock.patch.object(chat, "LLM_response",
                              return_value={"response": '{"answer": "21 days.", "confidence": 0.9}', "usage": None, "model": "m"}),
            mock.patch.object(chat_llm, "call_llm", side_effect=lambda *a, **k: FakeStream('{"answer": "21 days.", "confidence": 0.9}')),
            mock.patch.object(chat, "_analysis_pool", mock.MagicMock()),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        app = FastAPI()
        app.include_router(chat.employee_router)
        self.client = TestClient(app)

    def ask(self, tok, path="/employee/question"):
        start = time.perf_counter()
        res = self.client.post(path, params={"question": "How many leave days?", "session_id": "s1"},
                               headers={"Authorization": f"Bearer {tok}"})
        return res, time.perf_counter() - start

    def test_embedding_overlaps_with_the_session_lookup(self):
        res, elapsed = self.ask(token())
        self.assertEqual(res.status_code, 200)
        t = self.timeline.events
        self.assertLess(t["embed_start"], t["context_end"])  # started before the DB query finished
        self.assertLess(elapsed, 2 * STEP - 0.1)  # serially it takes >= 2 x STEP
        self.assertEqual(len(self.encoded), 1)
        self.assertTrue(self.encoded[0][1].startswith("embed"))

    def test_streaming_endpoint_prefetches_too(self):
        res, elapsed = self.ask(token(), "/employee/question/stream")
        self.assertIn('"type": "done"', res.text)
        self.assertLess(self.timeline.events["embed_start"], self.timeline.events["context_end"])

    def test_vector_and_text_are_identical_to_the_serial_path(self):
        self.ask(token())
        with mock.patch.object(chat, "_PREFETCH_EMBEDDING", False):
            _, serial_elapsed = self.ask(token())
        (parallel_text, parallel_thread), (serial_text, serial_thread) = self.encoded
        self.assertEqual(parallel_text, serial_text)
        self.assertTrue(parallel_thread.startswith("embed"))
        self.assertFalse(serial_thread.startswith("embed"))
        self.assertEqual(self.queries[0]["query_vector"], self.queries[1]["query_vector"])
        self.assertGreaterEqual(serial_elapsed, 2 * STEP)

    def test_a_forged_or_expired_token_never_costs_an_embedding(self):
        for bad in (token(key=ATTACKER), token(exp=int(time.time()) - 600), "not-a-jwt"):
            with self.subTest(token=bad[:12]):
                res, _ = self.ask(bad)
                self.assertEqual(res.status_code, 401)
        self.assertEqual(self.encoded, [])

    def test_a_remotely_verified_token_is_not_prefetched_or_verified_twice(self):
        c = claims()
        remote = mock.MagicMock(return_value=SimpleNamespace(user=SimpleNamespace(id=c["sub"])))
        with mock.patch.object(tv.Supabase_client.auth, "get_user", remote):
            res, _ = self.ask(jwt.encode(c, "project-secret", algorithm="HS256"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(remote.call_count, 1)
        self.assertEqual(len(self.encoded), 1)
        self.assertFalse(self.encoded[0][1].startswith("embed"))  # embedded serially, after auth

    def test_authorization_is_still_decided_by_the_session_check(self):
        with mock.patch.object(user_auth, "load_request_context", return_value=None):
            res, _ = self.ask(token())
        self.assertEqual(res.status_code, 401)
        self.assertEqual(self.queries, [])  # nothing was retrieved for the rejected request

    def test_embedding_failure_is_reported_as_before(self):
        with mock.patch.object(chat.encoder_model, "encode", side_effect=RuntimeError("model crashed")):
            client = TestClient(self.client.app, raise_server_exceptions=False)
            res = client.post("/employee/question", params={"question": "q"}, headers={"Authorization": f"Bearer {token()}"})
        self.assertEqual(res.status_code, 500)


class NetworkGuardTests(unittest.TestCase):
    def test_tests_cannot_reach_external_hosts(self):
        import httpx
        for url in ("https://openrouter.ai/api/v1/models", "https://example.supabase.co/auth/v1/user"):
            with self.subTest(url=url), self.assertRaises(httpx.ConnectError):
                httpx.get(url)

    def test_an_unmocked_llm_call_fails_instead_of_reaching_openrouter(self):
        import openai
        with self.assertRaises(openai.APIConnectionError):
            chat_llm.call_llm([{"role": "user", "content": "hi"}])


if __name__ == "__main__":
    unittest.main()
