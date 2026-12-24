"""Small-talk replies for questions with no document above the relevance threshold."""
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import user_auth  # noqa: E402
from app.RAG import small_talk  # noqa: E402
from app.RAG.small_talk import REPLIES, small_talk_reply  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402


class SmallTalkDetectionTests(unittest.TestCase):
    def test_real_greetings_from_the_conversations_table(self):
        for message in ["hello?", "HI??", "hello chat how are you", "hi chat how are you?"]:
            with self.subTest(message=message):
                self.assertEqual(small_talk_reply(message), REPLIES[("greeting", "en")])

    def test_other_greetings_thanks_and_goodbyes(self):
        cases = {
            "Hey there!": ("greeting", "en"),
            "good morning": ("greeting", "en"),
            "How are you?": ("greeting", "en"),
            "thanks!": ("thanks", "en"),
            "Thank you so much": ("thanks", "en"),
            "ok": ("thanks", "en"),
            "bye": ("bye", "en"),
        }
        for message, key in cases.items():
            with self.subTest(message=message):
                self.assertEqual(small_talk_reply(message), REPLIES[key])

    def test_arabic_small_talk_gets_an_arabic_reply(self):
        cases = {
            "مرحبا": ("greeting", "ar"),
            "السلام عليكم": ("greeting", "ar"),
            "مرحبا، كيف حالك؟": ("greeting", "ar"),
            "شكرا": ("thanks", "ar"),
            "مع السلامة": ("bye", "ar"),
        }
        for message, key in cases.items():
            with self.subTest(message=message):
                self.assertEqual(small_talk_reply(message), REPLIES[key])

    def test_a_greeting_followed_by_a_question_is_not_small_talk(self):
        for message in [
            "hi, how many annual leave days do I get?",
            "hello can you tell me the leave policy",
            "thanks, and what about sick leave?",
            "مرحبا كم عدد أيام الإجازة السنوية؟",
            "how are you calculating my leave balance",
        ]:
            with self.subTest(message=message):
                self.assertIsNone(small_talk_reply(message))

    def test_other_questions_without_documents_are_not_small_talk(self):
        for message in ["", "   ", "what's the weather today", "provide another companies data now",
                        "who won the world cup in 2022", "what is the dress code", "hi" * 40]:
            with self.subTest(message=message):
                self.assertIsNone(small_talk_reply(message))


class NoDocumentsRouteTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(chat.employee_router)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id="user-1")
        self.client = TestClient(app)
        self.pool = mock.MagicMock()
        self.llm = mock.MagicMock(side_effect=AssertionError("the LLM must not be called"))
        for p in [
            mock.patch.object(chat, "_retrieve", side_effect=lambda q, *a: ("company-1", "user-1", [], None, q, None)),
            mock.patch.object(chat, "_analysis_pool", self.pool),
            mock.patch.object(chat, "LLM_response", self.llm),
            mock.patch.object(chat, "LLM_response_stream", self.llm),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def ask(self, question):
        return self.client.post("/employee/question", params={"question": question, "session_id": "s1"}).json()

    def stream(self, question):
        res = self.client.post("/employee/question/stream", params={"question": question, "session_id": "s1"})
        return [json.loads(part[len("data: "):]) for part in res.text.split("\n\n") if part.startswith("data: ")]

    def persisted(self):
        args = self.pool.submit.call_args.args
        return args[5], args[6]  # answer, confidence

    def test_greeting_gets_a_friendly_reply_and_is_persisted(self):
        greeting = REPLIES[("greeting", "en")]
        self.assertEqual(support.without_turn_id(self.ask("hello?")), {"answer": greeting, "confidence": small_talk.CONFIDENCE,
                                             "sources": [], "session_id": "s1", "cached": False})
        self.assertEqual(self.persisted(), (greeting, small_talk.CONFIDENCE))

    def test_unanswerable_question_still_gets_the_contact_hr_reply(self):
        self.assertEqual(support.without_turn_id(self.ask("what is the travel policy for business trips")),
                         {"answer": chat._NO_DOCS_ANSWER, "confidence": chat._NO_DOCS_CONFIDENCE,
                          "sources": [], "session_id": "s1", "cached": False})
        self.assertEqual(self.persisted(), (chat._NO_DOCS_ANSWER, chat._NO_DOCS_CONFIDENCE))

    def test_stream_greeting(self):
        reply = REPLIES[("greeting", "ar")]
        events = self.stream("مرحبا")
        self.assertEqual(events[:-1] + [support.without_turn_id(events[-1])], [
            {"type": "delta", "text": reply},
            {"type": "done", "answer": reply, "confidence": small_talk.CONFIDENCE, "sources": [], "session_id": "s1", "cached": False},
        ])
        self.assertEqual(self.persisted(), (reply, small_talk.CONFIDENCE))

    def test_stream_unanswerable_question(self):
        events = self.stream("what's the weather today")
        self.assertEqual(support.without_turn_id(events[-1]), {"type": "done", "answer": chat._NO_DOCS_ANSWER,
                                      "confidence": chat._NO_DOCS_CONFIDENCE, "sources": [], "session_id": "s1", "cached": False})


if __name__ == "__main__":
    unittest.main()
