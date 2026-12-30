"""Small-talk replies: greetings, thanks and goodbyes are answered before any search."""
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

    def test_questions_about_the_assistant(self):
        for language, messages in {
            "en": ["who are you?", "Hi, who are you", "What can you do?", "what’s your name", "are you a real person?",
                   "how can you help me?", "tell me about yourself", "hello bro talk breif about yourself?"],
            "ar": ["من أنت؟", "مين انت", "مرحباً، من أنتَ؟", "ما اسمك؟", "ماذا يمكنك أن تفعل؟", "شو بتقدر تعمل؟",
                   "كيف يمكنك مساعدتي؟", "هل أنت روبوت؟", "عرفني بنفسك"],
        }.items():
            for message in messages:
                with self.subTest(message=message):
                    self.assertEqual(small_talk_reply(message), REPLIES[("about", language)])

    def test_openings_without_a_question_yet(self):
        for language, messages in {
            "en": ["can i ask you question?", "Can I ask you a question?", "hello, may I ask something?", "I have a question",
                   "I need help", "can you help me please?", "help"],
            "ar": ["ممكن أسألك سؤال؟", "هل يمكنني أن أسألك سؤالاً؟", "عندي سؤال", "السلام عليكم، لدي سؤال", "أحتاج إلى مساعدة",
                   "ممكن تساعدني؟", "هل يمكنك مساعدتي لو سمحت"],
        }.items():
            for message in messages:
                with self.subTest(message=message):
                    self.assertEqual(small_talk_reply(message), REPLIES[("opening", language)])

    def test_the_same_words_inside_a_real_question_are_not_small_talk(self):
        for message in [
            "can I ask you about sick leave?", "I have a question about my salary", "I need help with my insurance claim",
            "who are you reporting harassment to", "what can you do if my manager refuses my leave", "who is the HR manager",
            "what do you do in case of fire", "can I ask for unpaid leave", "tell me about the company",
            "tell me about your leave policy", "how do I ask for help", "what is your refund policy", "can you help me book leave",
            "عندي سؤال عن الإجازة", "ممكن أسألك عن الراتب؟", "من أنت مديره", "أحتاج مساعدة في التأمين", "من هو مدير الموارد البشرية؟",
            "ماذا تفعل الشركة عند الاستقالة", "كم يوم إجازة سنوية إلي؟", "ما الذي يجب أن أعرفه عن مدونة السلوك؟",
        ]:
            with self.subTest(message=message):
                self.assertIsNone(small_talk_reply(message))

    def test_every_kind_has_a_reply_in_both_languages_and_analysis_labels(self):
        from app.analysis.conversation_analysis import _SMALL_TALK
        kinds = {kind for _, kind, _ in small_talk._PATTERNS}
        self.assertEqual(set(REPLIES), {(k, l) for k in kinds for l in ("en", "ar")})
        self.assertEqual(set(_SMALL_TALK), kinds)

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
        self.retrieve = mock.MagicMock(side_effect=lambda q, *a: ("company-1", "user-1", [], None, q, None))
        self.profile = mock.MagicMock(return_value={"user_id": "user-1", "company_id": "company-1", "role": "employee"})
        for p in [
            mock.patch.object(chat, "_retrieve", self.retrieve),
            mock.patch.object(chat, "caller_profile", self.profile),
            mock.patch.object(chat, "_caller_namespace", return_value="ns-1"),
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
        args = self.pool.submit.call_args.args
        self.assertEqual((args[1], args[3], args[4]), ("company-1", "user-1", "hello?"))

    def test_small_talk_never_reaches_retrieval(self):
        # Retrieval is where the question is rewritten, embedded, matched against approved answers,
        # searched in Pinecone and looked up in the cache: none of it runs for small talk.
        for question in ["hello?", "thanks!", "bye", "مرحبا", "شكرا", "who are you?", "ممكن أسألك سؤال؟"]:
            with self.subTest(question=question):
                self.ask(question)
                self.stream(question)
        self.retrieve.assert_not_called()

    def test_a_question_still_goes_through_retrieval(self):
        self.ask("hi, how many annual leave days do I get?")
        self.retrieve.assert_called_once()

    def test_small_talk_from_a_removed_member_is_refused(self):
        self.profile.return_value = None
        res = self.client.post("/employee/question", params={"question": "hello", "session_id": "s1"})
        self.assertEqual(res.status_code, 404)
        self.pool.submit.assert_not_called()

    def test_small_talk_from_a_deleted_company_is_refused(self):
        with mock.patch.object(chat, "_caller_namespace", return_value=None):
            res = self.client.post("/employee/question/stream", params={"question": "hello", "session_id": "s1"})
        self.assertEqual(res.status_code, 404)
        self.pool.submit.assert_not_called()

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


class EarlyEmbeddingTests(unittest.TestCase):
    """The question is embedded while the session is checked, except for small talk."""

    def setUp(self):
        self.executor = mock.MagicMock()
        for p in [
            mock.patch.object(chat, "_EMBEDDING_EXECUTOR", self.executor),
            mock.patch.object(chat, "_PREFETCH_EMBEDDING", True),
            mock.patch.object(chat, "verifies_locally", return_value=True),
        ]:
            p.start()
            self.addCleanup(p.stop)
        self.credentials = SimpleNamespace(credentials="token")

    def test_small_talk_is_not_embedded(self):
        for question in ["hello?", "thanks!", "مرحبا"]:
            with self.subTest(question=question):
                self.assertIsNone(chat.start_question_embedding(question, self.credentials))
        self.executor.submit.assert_not_called()

    def test_a_question_is_embedded(self):
        self.assertIs(chat.start_question_embedding("what is the leave policy", self.credentials),
                      self.executor.submit.return_value)
        self.executor.submit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
