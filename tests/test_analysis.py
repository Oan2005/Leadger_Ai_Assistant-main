"""Conversation analysis: validated output, small talk without an LLM call, failures that raise."""
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from app.analysis import analysis_model, conversation_analysis as analysis  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402

GOOD = ('{"topic": "annual_leave", "department": "HR", "sentiment": "neutral", "resolved": true, '
        '"needs_hr_review": false, "missing_document": false}')


def reply(text, model="google/gemini-2.5-flash-lite"):
    return SimpleNamespace(model=model, choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


class ClassifyTests(unittest.TestCase):
    def classify(self, content=GOOD, error=None, question="How many leave days?"):
        create = mock.MagicMock(return_value=reply(content), side_effect=error)
        with mock.patch.object(analysis.client.chat.completions, "create", create):
            return analysis.classify(question, "21 days.", 0.9), create

    def test_valid_reply(self):
        fields, create = self.classify()
        self.assertEqual(fields["topic"], "annual_leave")
        kwargs = create.call_args.kwargs
        self.assertEqual(kwargs["messages"][0]["role"], "system")  # system prompt first
        self.assertEqual(kwargs["max_tokens"], analysis_model.MAX_TOKENS)
        self.assertEqual(kwargs["model"], analysis_model.MODEL)

    def test_code_fence_is_accepted(self):
        self.assertEqual(self.classify(f"```json\n{GOOD}\n```")[0]["department"], "HR")

    def test_the_llm_cannot_label_a_question_as_small_talk(self):  # it would disappear from every list
        self.assertEqual(self.classify(GOOD.replace("annual_leave", "small_talk"))[0]["topic"], "other")

    def test_unknown_topic_becomes_other(self):
        self.assertEqual(self.classify(GOOD.replace("annual_leave", "Parking Spaces"))[0]["topic"], "other")

    def test_invalid_replies_raise(self):
        for content in ["not json", GOOD.replace('"HR"', '"Marketing"'), '{"topic": "other"}', "", "[]"]:
            with self.subTest(content=content), self.assertRaises(analysis.AnalysisFailed):
                self.classify(content)

    def test_provider_errors_raise(self):
        with self.assertRaises(analysis.AnalysisFailed) as ctx:
            self.classify(error=RuntimeError("402 credits"))
        self.assertIn("402 credits", str(ctx.exception))

    def test_small_talk_needs_no_llm_call(self):
        for question, sentiment in [("hello chat", "neutral"), ("thanks!", "positive"), ("مرحبا", "neutral"),
                                    ("who are you?", "neutral"), ("عندي سؤال", "neutral")]:
            with self.subTest(question=question):
                fields, create = self.classify(question=question)
                create.assert_not_called()
                self.assertEqual(fields["topic"], "small_talk")
                self.assertEqual((fields["sentiment"], fields["resolved"], fields["needs_hr_review"]),
                                 (sentiment, True, False))


class AnalysisProcessTests(unittest.TestCase):
    def test_saves_the_fields(self):
        with mock.patch.object(analysis, "classify", return_value={"topic": "other", "department": "Other",
                                                                   "sentiment": "neutral", "resolved": True,
                                                                   "needs_hr_review": False, "missing_document": False}), \
                mock.patch.object(analysis, "insert_conversation_analysis", return_value=("row",)) as insert:
            analysis.analysis_process("c1", "q", "a", 0.5)
        self.assertEqual(insert.call_args.args[0].conversation_id, "c1")

    def test_save_failures_raise(self):
        with mock.patch.object(analysis, "classify", return_value={"topic": "other", "department": "Other",
                                                                   "sentiment": "neutral", "resolved": True,
                                                                   "needs_hr_review": False, "missing_document": False}):
            for kwargs in [dict(return_value=False), dict(side_effect=RuntimeError("db down"))]:
                with self.subTest(**{k: str(v) for k, v in kwargs.items()}), \
                        mock.patch.object(analysis, "insert_conversation_analysis", **kwargs), \
                        self.assertRaises(analysis.AnalysisFailed):
                    analysis.analysis_process("c1", "q", "a", 0.5)

    def test_unknown_conversation_raises(self):
        with mock.patch.object(analysis, "get_conversation_analysis", return_value=[]), \
                self.assertRaises(analysis.AnalysisFailed):
            analysis.analysis_process("missing")


class RouteLoggingTests(unittest.TestCase):
    def test_a_failed_analysis_is_logged_with_its_reason(self):
        with mock.patch.object(chat, "create_conversation", return_value={"success": True, "conversation_id": "c1"}), \
                mock.patch.object(chat, "analysis_process", side_effect=analysis.AnalysisFailed("402 credits")), \
                self.assertLogs(chat.logger, "WARNING") as logs:
            chat._persist_and_analyse("co", "s", "u", "q", "a", 0.5, 10.0, None, [])
        self.assertIn("402 credits", logs.output[0])
        self.assertIn("c1", logs.output[0])


if __name__ == "__main__":
    unittest.main()
