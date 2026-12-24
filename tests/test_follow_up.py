"""Conversation history: follow-up questions are rewritten into standalone ones before retrieval."""
import json
import unittest
from concurrent.futures import Future
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

import numpy as np  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import user_auth  # noqa: E402
from app.RAG import follow_up  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402

HISTORY = [{"question": "how long is maternity leave", "answer": "70 calendar days."}]
DOCS = [{"text": "Maternity leave is paid.", "document_id": "doc-1", "chunk_index": 0, "retrieval_score": 0.7,
         "source": "Leave.docx", "headings": "Maternity"}]


def llm_reply(text):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


class CleanHistoryTests(unittest.TestCase):
    def test_keeps_the_last_turns_trimmed(self):
        history = [{"question": f"q{i}", "answer": "a" * 5000} for i in range(6)]
        pairs = follow_up.clean_history(history)
        self.assertEqual([q for q, _ in pairs], ["q3", "q4", "q5"])
        self.assertEqual(len(pairs[0][1]), follow_up.MAX_ANSWER_CHARS)

    def test_skips_malformed_turns(self):
        history = [{"question": ""}, {"answer": "x"}, "text", None, {"question": "ok", "answer": None},
                   SimpleNamespace(question="model", answer="turn")]
        self.assertEqual(follow_up.clean_history(history), [("ok", ""), ("model", "turn")])
        self.assertEqual(follow_up.clean_history(None), [])


class StandaloneQuestionTests(unittest.TestCase):
    def rewrite(self, question, history=HISTORY, reply=None, error=None):
        create = mock.MagicMock(return_value=llm_reply(reply), side_effect=error)
        with mock.patch.object(follow_up._client.chat.completions, "create", create):
            return follow_up.standalone_question(question, history), create

    def test_without_history_nothing_is_called(self):
        result, create = self.rewrite("is it paid?", history=[])
        self.assertEqual(result, "is it paid?")
        create.assert_not_called()

    def test_rewrites_a_follow_up(self):
        result, create = self.rewrite("is it paid?", reply=' "Is maternity leave paid?" ')
        self.assertEqual(result, "Is maternity leave paid?")
        prompt = create.call_args.kwargs["messages"][1]["content"]
        self.assertIn("how long is maternity leave", prompt)
        self.assertIn("is it paid?", prompt)

    def test_failures_fall_back_to_the_question_as_asked(self):
        for reply, error in [(None, RuntimeError("provider down")), ("", None), ("x" * 2000, None)]:
            with self.subTest(reply=reply, error=error):
                self.assertEqual(self.rewrite("is it paid?", reply=reply, error=error)[0], "is it paid?")


class RetrieveTests(unittest.TestCase):
    """_retrieve searches, and caches under, the standalone question."""

    def setUp(self):
        self.encoded = []
        self.searched = []
        for p in [
            mock.patch.object(chat, "caller_profile", return_value={"company_id": "company-1", "user_id": "user-1"}),
            mock.patch.object(chat, "_caller_namespace", return_value="ns"),
            mock.patch.object(chat.document_access, "for_person", return_value=None),
            mock.patch.object(chat.encoder_model, "encode", side_effect=self.encode),
            mock.patch.object(chat.retrieval, "pinecone_query", side_effect=self.query),
            mock.patch.object(chat.response_cache, "ENABLED", True),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def encode(self, text):
        self.encoded.append(text)
        return np.ones(4, dtype=np.float32)

    def query(self, employee_question, **kwargs):
        self.searched.append(employee_question)
        return DOCS

    def retrieve(self, question, history, rewritten, prefetched=None):
        with mock.patch.object(chat, "standalone_question", return_value=rewritten) as rewrite:
            result = chat._retrieve(question, SimpleNamespace(id="user-1"), prefetched, history)
        return result, rewrite

    def test_a_follow_up_is_searched_and_cached_as_its_standalone_question(self):
        prefetched = Future()
        (_, _, _, cache_request, search_question, _), _ = self.retrieve(
            "is it paid?", HISTORY, "Is maternity leave paid?", prefetched)
        self.assertEqual(search_question, "Is maternity leave paid?")
        self.assertEqual(self.searched, ["Is maternity leave paid?"])
        self.assertEqual(self.encoded, ["is maternity leave paid"])  # normalized, not the prefetched text
        self.assertTrue(prefetched.cancelled())
        self.assertEqual(cache_request.question, "is maternity leave paid")

    def test_the_reply_language_scope_comes_from_the_question_as_typed(self):
        arabic = "هل هي مدفوعة الأجر؟"
        (_, _, _, cache_request, _, _), _ = self.retrieve(arabic, HISTORY, "Is maternity leave paid?")
        (_, _, _, english_request, _, _), _ = self.retrieve("is it paid?", HISTORY, "Is maternity leave paid?")
        self.assertNotEqual(cache_request.cache_key, english_request.cache_key)

    def test_greetings_skip_the_rewrite(self):
        (_, _, _, _, search_question, _), rewrite = self.retrieve("thanks!", HISTORY, "unused")
        rewrite.assert_not_called()
        self.assertEqual(search_question, "thanks!")

    def test_without_history_the_prefetched_embedding_is_used(self):
        prefetched = Future()
        prefetched.set_result(np.zeros(4, dtype=np.float32))
        (_, _, _, _, search_question, _), rewrite = self.retrieve("is it paid?", None, "unused", prefetched)
        rewrite.assert_not_called()
        self.assertEqual(search_question, "is it paid?")
        self.assertEqual(self.encoded, [])


class RouteTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(chat.employee_router)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id="user-1")
        self.client = TestClient(app)
        self.pool = mock.MagicMock()
        self.retrieve_calls = []

        def retrieve(question, user, vector, history):
            self.retrieve_calls.append(history)
            rewritten = "Is maternity leave paid?" if history else question
            return "company-1", "user-1", DOCS, None, rewritten, None

        for p in [
            mock.patch.object(chat, "_retrieve", side_effect=retrieve),
            mock.patch.object(chat, "_analysis_pool", self.pool),
            mock.patch.object(chat, "_serve_from_cache", return_value=None),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def persisted_question(self):
        calls = [c.args for c in self.pool.submit.call_args_list if c.args[0] is chat._persist_and_analyse]
        return calls[0][4]

    def test_answers_the_standalone_question_in_the_language_typed(self):
        reply = {"response": '{"answer": "نعم.", "sources": [1], "confidence": 0.9}', "usage": None, "model": "m"}
        with mock.patch.object(chat, "LLM_response", return_value=reply) as llm:
            res = self.client.post("/employee/question", params={"question": "هل هي مدفوعة؟", "session_id": "s1"},
                                   json={"history": HISTORY})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(llm.call_args.kwargs, {"employee_question": "Is maternity leave paid?", "docs": DOCS,
                                                "language": "ar"})
        self.assertEqual(self.retrieve_calls[0][0].question, HISTORY[0]["question"])
        self.assertEqual(self.persisted_question(), "هل هي مدفوعة؟")  # stored as the employee typed it

    def test_stream_accepts_history(self):
        seen = {}

        def fake_stream(employee_question, docs, language=None):
            seen.update(question=employee_question, language=language)
            yield "done", {"answer": "Yes.", "sources": [], "confidence": 0.9, "usage": None, "model": "m"}

        with mock.patch.object(chat, "LLM_response_stream", fake_stream):
            res = self.client.post("/employee/question/stream", params={"question": "is it paid?"},
                                   json={"history": HISTORY})
        events = [json.loads(p[len("data: "):]) for p in res.text.split("\n\n") if p.startswith("data: ")]
        self.assertEqual(events[-1]["type"], "done")
        self.assertEqual(seen, {"question": "Is maternity leave paid?", "language": "en"})

    def test_history_is_optional(self):
        reply = {"response": '{"answer": "Yes.", "sources": [], "confidence": 0.9}', "usage": None, "model": "m"}
        with mock.patch.object(chat, "LLM_response", return_value=reply):
            res = self.client.post("/employee/question", params={"question": "is maternity leave paid?"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.retrieve_calls, [None])

    def test_oversized_history_is_rejected(self):
        res = self.client.post("/employee/question", params={"question": "q"},
                               json={"history": [{"question": "q", "answer": "a"}] * 51})
        self.assertEqual(res.status_code, 422)
        res = self.client.post("/employee/question", params={"question": "q"},
                               json={"history": [{"question": "q" * 4001}]})
        self.assertEqual(res.status_code, 422)


if __name__ == "__main__":
    unittest.main()
