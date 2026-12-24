"""Citations: the LLM's cited document numbers become the files and sections shown with the answer."""
import json
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import user_auth  # noqa: E402
from app.RAG import response_cache  # noqa: E402
from app.RAG.citations import cited_sources  # noqa: E402
from app.RAG.vector_database.llm_response import LLM  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402

DOCS = [
    {"text": "a", "document_id": "doc-leave", "chunk_index": 3, "retrieval_score": 0.7,
     "source": "Leave_Policy.docx", "headings": "2. Annual Leave > 2.1 Entitlement"},
    {"text": "b", "document_id": "doc-hb", "chunk_index": 9, "retrieval_score": 0.6,
     "source": "Handbook.docx", "headings": "Root"},
    {"text": "c", "document_id": "doc-leave", "chunk_index": 4, "retrieval_score": 0.6,
     "source": "Leave_Policy.docx", "headings": "2. Annual Leave > 2.3 Carry Over"},
    {"text": "d", "document_id": "doc-leave", "chunk_index": 5, "retrieval_score": 0.5,
     "source": "Leave_Policy.docx", "headings": "2. Annual Leave > 2.1 Entitlement"},
]
LEAVE = {"document_id": "doc-leave", "filename": "Leave_Policy.docx",
         "sections": ["2. Annual Leave > 2.1 Entitlement", "2. Annual Leave > 2.3 Carry Over"]}
HANDBOOK = {"document_id": "doc-hb", "filename": "Handbook.docx", "sections": []}


class ParseSourcesTests(unittest.TestCase):
    def parse(self, sources, doc_count=4):
        raw = json.dumps({"answer": "21 days.", "sources": sources, "confidence": 0.9})
        return LLM.parse_llm_answer(raw, doc_count=doc_count)["sources"]

    def test_valid_numbers_in_order(self):
        self.assertEqual(self.parse([3, 1]), [3, 1])

    def test_malformed_entries_are_dropped_not_fatal(self):
        self.assertEqual(self.parse([1, "2", 2.0, 0, 5, -1, True, None, "x", 1]), [1, 2])
        for value in ("1, 2", None, {"1": 1}, 3):
            with self.subTest(sources=value):
                self.assertEqual(self.parse(value), [])

    def test_missing_key_means_no_sources(self):
        self.assertEqual(LLM.parse_llm_answer('{"answer": "Hi.", "confidence": 1}')["sources"], [])

    def test_cut_off_json_has_no_sources(self):
        self.assertEqual(LLM.parse_llm_answer('{"answer": "21 days.", "sources": [1')["sources"], [])


class CitedSourcesTests(unittest.TestCase):
    def test_grouped_by_file_in_first_cited_order_with_unique_sections(self):
        self.assertEqual(cited_sources([2, 1, 3, 4], DOCS, "21 days."), [HANDBOOK, LEAVE])

    def test_root_heading_is_not_a_section(self):
        self.assertEqual(cited_sources([2], DOCS, "x")[0]["sections"], [])

    def test_out_of_range_and_non_int_numbers_are_ignored(self):
        self.assertEqual(cited_sources([0, 9, "1", 2], DOCS, "x"), [HANDBOOK])

    def test_nothing_cited(self):
        self.assertEqual(cited_sources([], DOCS, "x"), [])
        self.assertEqual(cited_sources([1], [], "x"), [])

    def test_a_not_found_answer_cites_nothing(self):
        answer = "I couldn't find salary information in the available HR documents."
        self.assertEqual(cited_sources([1], DOCS, answer), [])

    def test_chunks_without_file_metadata_still_cite_the_document(self):
        old = [{"text": "a", "document_id": "doc-old", "chunk_index": 0}]
        self.assertEqual(cited_sources([1], old, "x"),
                         [{"document_id": "doc-old", "filename": None, "sections": []}])


class RouteTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(chat.employee_router)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id="user-1")
        self.client = TestClient(app)
        self.pool = mock.MagicMock()
        self.hit = None
        for p in [
            mock.patch.object(chat, "_retrieve", side_effect=lambda q, *a: ("company-1", "user-1", DOCS, "cache-req", q, None)),
            mock.patch.object(chat, "_analysis_pool", self.pool),
            mock.patch.object(chat, "_serve_from_cache", side_effect=lambda *a: self.hit),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def stored_sources(self):
        stores = [c.args for c in self.pool.submit.call_args_list if c.args[0] is response_cache.store]
        return stores[0][6]

    def events(self, res):
        return [json.loads(p[len("data: "):]) for p in res.text.split("\n\n") if p.startswith("data: ")]

    def test_answer_returns_and_caches_its_sources(self):
        reply = {"response": '{"answer": "21 days.", "sources": [1, 3], "confidence": 0.9}', "usage": None, "model": "m"}
        with mock.patch.object(chat, "LLM_response", return_value=reply):
            res = self.client.post("/employee/question", params={"question": "How much leave?", "session_id": "s1"})
        self.assertEqual(res.json()["sources"], [LEAVE])
        self.assertEqual(self.stored_sources(), [LEAVE])

    def test_numbers_beyond_the_retrieved_chunks_are_dropped(self):
        reply = {"response": '{"answer": "21 days.", "sources": [7], "confidence": 0.9}', "usage": None, "model": "m"}
        with mock.patch.object(chat, "LLM_response", return_value=reply):
            res = self.client.post("/employee/question", params={"question": "How much leave?", "session_id": "s1"})
        self.assertEqual(res.json()["sources"], [])

    def test_stream_done_event_carries_the_sources(self):
        def fake_stream(employee_question, docs, language=None):
            yield "delta", "21 days."
            yield "done", {"answer": "21 days.", "sources": [2], "confidence": 0.9, "usage": None, "model": "m"}
        with mock.patch.object(chat, "LLM_response_stream", fake_stream):
            res = self.client.post("/employee/question/stream", params={"question": "How much leave?", "session_id": "s1"})
        self.assertEqual(self.events(res)[-1]["sources"], [HANDBOOK])
        self.assertEqual(self.stored_sources(), [HANDBOOK])

    def test_cache_hit_returns_the_stored_sources(self):
        self.hit = response_cache.CacheHit("e1", "company-1", "21 days.", 0.9, "exact", 1.0, 10, [LEAVE])
        llm = mock.MagicMock(side_effect=AssertionError("the LLM must not be called"))
        with mock.patch.object(chat, "LLM_response", llm), mock.patch.object(chat, "LLM_response_stream", llm):
            res = self.client.post("/employee/question", params={"question": "How much leave?", "session_id": "s1"})
            streamed = self.client.post("/employee/question/stream", params={"question": "How much leave?", "session_id": "s1"})
        self.assertEqual(res.json()["sources"], [LEAVE])
        self.assertTrue(res.json()["cached"])
        self.assertEqual(self.events(streamed)[-1]["sources"], [LEAVE])


class CacheStorageTests(unittest.TestCase):
    """The cache keeps an answer's sources and hands them back on a hit."""

    def request(self):
        return response_cache.CacheRequest(
            company_id="company-1", cache_key="key", generation_fp="g", context_fp="c", question="leave",
            embedding=(1.0, 0.0), document_ids=("doc-leave",), context_words=frozenset(),
        )

    @contextmanager
    def database(self, rows=()):
        cursor = mock.MagicMock()
        cursor.fetchall.return_value = list(rows)
        cursor.rowcount = 1
        conn = mock.MagicMock()
        conn.cursor.return_value.__enter__.return_value = cursor
        connect = mock.MagicMock()
        connect.return_value.__enter__.return_value = conn
        with mock.patch.object(response_cache, "connect_to_database", connect):
            yield cursor

    def test_store_saves_the_sources_as_json(self):
        with self.database() as cursor:
            self.assertTrue(response_cache.store(self.request(), "21 days.", 0.9, None, "m", [LEAVE]))
        params = cursor.execute.call_args_list[-1].args[1]
        self.assertEqual(json.loads(params[-1]), [LEAVE])

    def test_lookup_returns_the_sources(self):
        row = ("e1", "company-1", "key", "leave", [1.0, 0.0], "21 days.", 0.9, 10, [LEAVE])
        with self.database([row]):
            hit = response_cache.lookup(self.request())
        self.assertEqual(hit.sources, [LEAVE])


if __name__ == "__main__":
    unittest.main()
