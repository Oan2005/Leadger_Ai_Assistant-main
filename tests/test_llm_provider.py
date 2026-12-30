"""Choosing the LLM service (app/llm_provider.py)."""
import os
import unittest
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from app import llm_provider  # noqa: E402
from app.analysis import analysis_model  # noqa: E402
from app.RAG import approved_answers, follow_up  # noqa: E402
from app.RAG.vector_database.llm_response import LLM, LLM_client  # noqa: E402


def select(**env):
    with mock.patch.dict(os.environ, env):
        return llm_provider._select()


class SelectTests(unittest.TestCase):
    def test_openrouter_is_the_default(self):
        for value in ("", " ", "OpenRouter"):
            self.assertIs(select(LLM_PROVIDER=value), llm_provider.PROVIDERS["openrouter"])

    def test_groq_can_be_chosen(self):
        self.assertIs(select(LLM_PROVIDER=" Groq "), llm_provider.PROVIDERS["groq"])

    def test_a_typo_stops_the_app_with_the_valid_names(self):
        with self.assertRaisesRegex(RuntimeError, "openrouter, groq"):
            select(LLM_PROVIDER="grok")

    def test_groq_without_its_key_stops_the_app(self):
        with self.assertRaisesRegex(RuntimeError, "GROQ_API_KEY"):
            select(LLM_PROVIDER="groq", GROQ_API_KEY="")

    def test_each_service_gets_its_own_address_and_key(self):
        for name, host, key in (("openrouter", "openrouter.ai", "test-openai-key"), ("groq", "api.groq.com", "test-groq-key")):
            with mock.patch.object(llm_provider, "provider", llm_provider.PROVIDERS[name]):
                client = llm_provider.make_client(timeout=5.0, max_retries=0)
            self.assertEqual((client.base_url.host, client.api_key), (host, key))

    def test_groqs_jobs_use_different_models_because_its_limits_are_per_model(self):
        groq = llm_provider.PROVIDERS["groq"]
        self.assertEqual(len({groq.chat.model, groq.helper.model, groq.analysis.model}), 3)
        for job in (groq.chat, groq.helper, groq.analysis):
            self.assertNotIn("models", job.extra_body)  # OpenRouter only


class WiringTests(unittest.TestCase):
    def test_every_llm_call_uses_the_chosen_service(self):
        chosen = llm_provider.PROVIDERS["openrouter"]
        self.assertEqual(LLM_client.client.base_url.host, "openrouter.ai")
        self.assertEqual(analysis_model.client.base_url.host, "openrouter.ai")
        self.assertEqual((LLM._MODEL, LLM._EXTRA_BODY), (chosen.chat.model, chosen.chat.extra_body))
        for module in (follow_up, approved_answers):
            self.assertEqual((module._MODEL, module._EXTRA_BODY), (chosen.helper.model, chosen.helper.extra_body))
        self.assertEqual(analysis_model.EXTRA_BODY["models"], [analysis_model.MODEL, "openai/gpt-oss-20b"])


if __name__ == "__main__":
    unittest.main()
