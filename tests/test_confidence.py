"""Blended answer confidence: the LLM's own rating times retrieval support."""
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import user_auth  # noqa: E402
from app.RAG import confidence, small_talk  # noqa: E402
from app.RAG.small_talk import REPLIES  # noqa: E402
from app.RAG.vector_database import query as retrieval  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402


LOW, FULL = retrieval._MIN_SCORE, confidence.RETRIEVAL_FULL_SUPPORT


def at(fraction):
    """The top-1 score at this fraction of the way from the threshold to full support."""
    return LOW + fraction * (FULL - LOW)


def docs(*scores):
    return [{"text": f"chunk {i}", "document_id": "doc-1", "chunk_index": i, "retrieval_score": s}
            for i, s in enumerate(scores)]


class RetrievalSupportTests(unittest.TestCase):
    def test_ramp_runs_from_the_relevance_threshold_to_full_support(self):
        self.assertEqual(confidence.retrieval_support(retrieval._MIN_SCORE), 0.0)
        self.assertEqual(confidence.retrieval_support(confidence.RETRIEVAL_FULL_SUPPORT), 1.0)
        self.assertAlmostEqual(confidence.retrieval_support((retrieval._MIN_SCORE + confidence.RETRIEVAL_FULL_SUPPORT) / 2), 0.5)

    def test_ramp_is_clamped(self):
        self.assertEqual(confidence.retrieval_support(0.2), 0.0)
        self.assertEqual(confidence.retrieval_support(0.95), 1.0)


class BlendedConfidenceTests(unittest.TestCase):
    def test_strong_retrieval_keeps_the_llm_rating(self):
        self.assertEqual(confidence.blended_confidence(0.95, docs(FULL + 0.1, LOW + 0.01)), 0.95)

    def test_uses_the_best_chunk_whatever_the_order(self):
        self.assertEqual(confidence.blended_confidence(0.9, docs(LOW + 0.01, FULL + 0.1)), 0.9)

    def test_a_confident_refusal_on_weak_retrieval_is_low(self):
        # O7: "provide another companies data now" was rated 1.0 in one run, on weak retrieval.
        self.assertLess(confidence.blended_confidence(1.0, docs(at(0.25))), 0.4)

    def test_an_answer_from_loosely_related_chunks_is_not_well_supported(self):
        # O7: leadger has no leave policy, yet "leave policy please in a structure way" was rated
        # 0.75-0.85 on middling retrieval.
        self.assertLess(confidence.blended_confidence(0.85, docs(at(0.6))), 0.7)

    def test_the_llm_saying_the_documents_do_not_support_it_stays_low(self):
        self.assertEqual(confidence.blended_confidence(0.0, docs(0.9)), 0.0)

    def test_no_documents_means_no_confidence(self):
        self.assertEqual(confidence.blended_confidence(0.9, []), 0.0)


class RouteTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(chat.employee_router)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id="user-1")
        self.client = TestClient(app)
        self.pool = mock.MagicMock()
        self.docs = docs(at(0.5))  # retrieval support 0.5
        for p in [
            mock.patch.object(chat, "_retrieve", side_effect=lambda q, *a: ("company-1", "user-1", self.docs, "cache-req", q, None)),
            mock.patch.object(chat, "_analysis_pool", self.pool),
            mock.patch.object(chat, "_serve_from_cache", return_value=None),
            mock.patch.object(chat, "caller_profile", return_value={"user_id": "user-1", "company_id": "company-1"}),
            mock.patch.object(chat, "_caller_namespace", return_value="ns-1"),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def submitted(self, fn):
        return [c.args for c in self.pool.submit.call_args_list if c.args[0] is fn]

    def test_answer_persisted_and_cached_with_the_blended_confidence(self):
        reply = {"response": '{"answer": "21 days.", "confidence": 0.9}', "usage": None, "model": "m"}
        with mock.patch.object(chat, "LLM_response", return_value=reply):
            res = self.client.post("/employee/question", params={"question": "How much leave?", "session_id": "s1"})
        self.assertEqual(res.json()["confidence"], 0.45)
        self.assertEqual(self.submitted(chat._persist_and_analyse)[0][6], 0.45)
        self.assertEqual(self.submitted(chat.response_cache.store)[0][3], 0.45)

    def test_stream_reports_persists_and_caches_the_blended_confidence(self):
        def fake_stream(employee_question, docs, language=None):
            yield "delta", "21 days."
            yield "done", {"answer": "21 days.", "confidence": 0.9, "usage": None, "model": "m"}
        with mock.patch.object(chat, "LLM_response_stream", fake_stream):
            res = self.client.post("/employee/question/stream", params={"question": "How much leave?", "session_id": "s1"})
        events = [json.loads(p[len("data: "):]) for p in res.text.split("\n\n") if p.startswith("data: ")]
        self.assertEqual(events[-1]["confidence"], 0.45)
        self.assertEqual(self.submitted(chat._persist_and_analyse)[0][6], 0.45)
        self.assertEqual(self.submitted(chat.response_cache.store)[0][3], 0.45)

    def test_a_greeting_gets_the_canned_reply_even_when_a_chunk_passes_the_threshold(self):
        self.docs = docs(LOW + 0.1)  # a greeting would match some chunk above the threshold (never searched now)
        llm = mock.MagicMock(side_effect=AssertionError("the LLM must not be called"))
        with mock.patch.object(chat, "LLM_response", llm):
            res = self.client.post("/employee/question", params={"question": "مرحبا", "session_id": "s1"})
        self.assertEqual(res.json()["answer"], REPLIES[("greeting", "ar")])
        self.assertEqual(res.json()["confidence"], small_talk.CONFIDENCE)
        persisted = self.submitted(chat._persist_and_analyse)[0]
        self.assertEqual(persisted[9], [])  # no documents linked to a greeting

    def test_cache_fingerprint_changes_with_the_confidence_formula(self):
        with mock.patch.object(confidence, "VERSION", "something-else"):
            other = chat.response_cache.fingerprint(
                chat.GENERATION_FINGERPRINT,
                {"top_k": chat._TOP_K, "min_score": retrieval._MIN_SCORE,
                 "embedding_model": chat.EMBEDDING_MODEL_NAME, "confidence": confidence.VERSION},
            )
        self.assertNotEqual(other, chat._CACHE_GENERATION_FP)


if __name__ == "__main__":
    unittest.main()
