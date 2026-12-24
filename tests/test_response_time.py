"""response_time_ms is what the employee waited: from the request to the complete answer, for every
kind of reply (LLM, streamed, cached, canned), including the session check and retrieval."""
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import user_auth  # noqa: E402
from app.RAG import response_cache  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402

RETRIEVAL_S = 0.08
LLM_S = 0.06
DOCS = [{"text": "t", "document_id": "d", "chunk_index": 0, "retrieval_score": 0.7}]


class ResponseTimeTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(chat.employee_router)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id="user-1")
        self.client = TestClient(app)
        self.pool = mock.MagicMock()
        self.docs = DOCS
        self.hit = None

        def slow_retrieve(question, *args):
            time.sleep(RETRIEVAL_S)
            return "company-1", "user-1", self.docs, "cache-req", question, None

        for p in [
            mock.patch.object(chat, "_retrieve", side_effect=slow_retrieve),
            mock.patch.object(chat, "_analysis_pool", self.pool),
            mock.patch.object(chat.response_cache, "lookup", side_effect=lambda req: self.hit),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def recorded_ms(self):
        [call] = [c for c in self.pool.submit.call_args_list if c.args[0] is chat._persist_and_analyse]
        return call.args[7]

    def test_llm_answer_includes_retrieval(self):
        def slow_llm(**kwargs):
            time.sleep(LLM_S)
            return {"response": '{"answer": "Yes.", "sources": [], "confidence": 0.9}', "usage": None, "model": "m"}
        with mock.patch.object(chat, "LLM_response", side_effect=slow_llm):
            self.client.post("/employee/question", params={"question": "q?"})
        self.assertGreaterEqual(self.recorded_ms(), (RETRIEVAL_S + LLM_S) * 1000)

    def test_stream_counts_until_the_answer_is_complete(self):
        def slow_stream(employee_question, docs, language=None):
            yield "delta", "Ye"
            time.sleep(LLM_S)
            yield "delta", "s."
            yield "done", {"answer": "Yes.", "sources": [], "confidence": 0.9, "usage": None, "model": "m"}
        with mock.patch.object(chat, "LLM_response_stream", slow_stream):
            self.client.post("/employee/question/stream", params={"question": "q?"})
        self.assertGreaterEqual(self.recorded_ms(), (RETRIEVAL_S + LLM_S) * 1000)

    def test_canned_replies_are_no_longer_zero(self):
        self.docs = []
        for path in ("/employee/question", "/employee/question/stream"):
            with self.subTest(path=path):
                self.pool.reset_mock()
                self.client.post(path, params={"question": "what is the travel policy"})
                self.assertGreaterEqual(self.recorded_ms(), RETRIEVAL_S * 1000)

    def test_cache_hits_include_retrieval(self):
        self.hit = response_cache.CacheHit("e1", "company-1", "Yes.", 0.9, "exact", 1.0, 10, [])
        self.client.post("/employee/question", params={"question": "q?"})
        self.assertGreaterEqual(self.recorded_ms(), RETRIEVAL_S * 1000)


if __name__ == "__main__":
    unittest.main()
