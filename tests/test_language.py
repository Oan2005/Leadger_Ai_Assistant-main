"""Replies follow the language of the question."""
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import user_auth  # noqa: E402
from app.RAG.language import ARABIC, ENGLISH, reply_language  # noqa: E402
from app.RAG.vector_database.llm_response import LLM  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402


class ReplyLanguageTests(unittest.TestCase):
    def test_arabic(self):
        self.assertEqual(reply_language("كم عدد أيام الإجازة السنوية؟"), ARABIC)

    def test_english(self):
        self.assertEqual(reply_language("How many annual leave days do I get?"), ENGLISH)

    def test_arabic_with_product_names_is_arabic(self):
        self.assertEqual(reply_language("ما الفرق بين OneDrive و SharePoint؟"), ARABIC)
        self.assertEqual(reply_language("شو سياسة الـ remote work عندكم؟"), ARABIC)

    def test_english_with_an_arabic_word_is_english(self):
        self.assertEqual(reply_language("What does مرحبا mean in the onboarding guide?"), ENGLISH)

    def test_no_letters_defaults_to_english(self):
        for text in ["", "   ", "2026?", None]:
            with self.subTest(text=text):
                self.assertEqual(reply_language(text), ENGLISH)


class PromptTests(unittest.TestCase):
    def user_prompt(self, question):
        return LLM._build_messages(question, [{"text": "Annual leave is 21 days."}])[1]["content"]

    def test_the_prompt_names_the_reply_language(self):
        self.assertIn("Reply language: Arabic", self.user_prompt("كم عدد أيام الإجازة؟"))
        self.assertIn("Reply language: English", self.user_prompt("How much leave?"))

    def test_the_system_prompt_explains_the_rule(self):
        self.assertIn("reply language named in the user message", LLM.System_prompt)


class RouteTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(chat.employee_router)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id="user-1")
        self.client = TestClient(app)
        self.docs = []
        for p in [
            mock.patch.object(chat, "_retrieve", side_effect=lambda q, *a: ("company-1", "user-1", self.docs, None, q, None)),
            mock.patch.object(chat, "_analysis_pool", mock.MagicMock()),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def post(self, path, question):
        return self.client.post(path, params={"question": question, "session_id": "s1"})

    def test_no_documents_reply_in_arabic(self):
        res = self.post("/employee/question", "ما هي سياسة السفر لرحلات العمل؟").json()
        self.assertEqual(res["answer"], chat._NO_DOCS_ANSWERS[ARABIC])

    def test_no_documents_reply_in_english_is_unchanged(self):
        res = self.post("/employee/question", "what is the travel policy").json()
        self.assertEqual(res["answer"], chat._NO_DOCS_ANSWER)

    def test_unreadable_answer_error_in_arabic(self):
        self.docs = [{"text": "x", "document_id": "d", "chunk_index": 0, "retrieval_score": 0.9}]
        with mock.patch.object(chat, "LLM_response", return_value={"response": "not json", "usage": None, "model": "m"}):
            res = self.post("/employee/question", "كم عدد أيام الإجازة؟")
        self.assertEqual(res.status_code, 502)
        self.assertEqual(res.json()["detail"], chat._UNREADABLE_ANSWERS[ARABIC])

    def test_stream_error_in_arabic(self):
        self.docs = [{"text": "x", "document_id": "d", "chunk_index": 0, "retrieval_score": 0.9}]

        def broken(**kwargs):
            raise RuntimeError("provider down")
            yield  # pragma: no cover

        with mock.patch.object(chat, "LLM_response_stream", broken):
            res = self.post("/employee/question/stream", "كم عدد أيام الإجازة؟")
        events = [json.loads(p[len("data: "):]) for p in res.text.split("\n\n") if p.startswith("data: ")]
        self.assertEqual(events[-1], {"type": "error", "detail": chat._STREAM_ERRORS[ARABIC]})


class CacheScopeTests(unittest.TestCase):
    def scope_for(self, question):
        with mock.patch.object(chat, "caller_profile", return_value={"company_id": "c1", "user_id": "u1"}), \
             mock.patch.object(chat, "_caller_namespace", return_value="acme"), \
             mock.patch.object(chat.document_access, "for_person", return_value=None), \
             mock.patch.object(chat, "encoder_model", SimpleNamespace(encode=lambda text: [0.1, 0.2])), \
             mock.patch.object(chat.retrieval, "pinecone_query", return_value=[]), \
             mock.patch.object(chat.response_cache, "prepare") as prepare:
            chat._retrieve(question, SimpleNamespace(id="u1"))
        return prepare.call_args.kwargs["access_scope"]

    def test_arabic_and_english_questions_never_share_cache_entries(self):
        self.assertEqual(self.scope_for("What is the difference between OneDrive and SharePoint?"),
                         "namespace:acme|lang:en")
        self.assertEqual(self.scope_for("ما الفرق بين OneDrive و SharePoint؟"), "namespace:acme|lang:ar")


if __name__ == "__main__":
    unittest.main()
