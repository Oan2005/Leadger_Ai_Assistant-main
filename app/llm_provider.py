"""
llm_provider
============

Which service runs the LLM calls: LLM_PROVIDER=openrouter (default) or groq.

Groq has a free plan, which is enough for testing but not for customers: measured 2026-12-30, each
model allows 100 requests a day and 8,000 tokens a minute. The limits are per model, so the three jobs
below use three different ones and don't use up each other's allowance.

  CHAT      answers from the documents (app/RAG/vector_database/llm_response/LLM.py)
  HELPER    follow-up rewrites and approved-answer checks: very short replies, so no reasoning
  ANALYSIS  labels each conversation in the background (app/analysis/analysis_model.py)
"""
import os
from dataclasses import dataclass, field

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()


@dataclass(frozen=True)
class Job:
    model: str
    # Sent with each request on top of the standard parameters; differs per service.
    extra_body: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Provider:
    base_url: str
    key_name: str
    chat: Job
    helper: Job
    analysis: Job


_FLASH_LITE = "google/gemini-2.5-flash-lite"

PROVIDERS = {
    # "models": OpenRouter tries them in order when the one before fails.
    "openrouter": Provider(
        base_url="https://openrouter.ai/api/v1",
        key_name="OPENAI_API_KEY",
        # google/gemini-2.5-flash was retired from OpenRouter (it silently dropped out of the chain);
        # flash-lite replaced it after the O7 benchmark: valid JSON on 40/40 questions, ~0.9 s per
        # answer, and it refuses rather than guesses.
        #
        # Reasoning stays on. With it off (O7, 20 real questions x 2), the first answer text arrived
        # ~0.7 s sooner (1.0 s vs 1.7 s p50), but answers dropped listed conditions, ignored requests
        # for structured output and blurred which document a statement came from. effort="low" was no
        # faster.
        chat=Job("inclusionai/ling-3.0-flash", {
            "models": ["inclusionai/ling-3.0-flash", _FLASH_LITE, "openai/gpt-5-mini"],
            "reasoning": {"enabled": True},
        }),
        # No "reasoning" setting: flash-lite doesn't reason by default, and {"enabled": false} made
        # OpenRouter reject some requests outright ("Reasoning is mandatory for this endpoint", 5 of 36).
        helper=Job(_FLASH_LITE, {"models": [_FLASH_LITE, "openai/gpt-5-mini"]}),
        analysis=Job(_FLASH_LITE, {"models": [_FLASH_LITE, "openai/gpt-oss-20b"]}),
    ),
    "groq": Provider(
        base_url="https://api.groq.com/openai/v1",
        key_name="GROQ_API_KEY",
        # Compared 2026-12-30 on 6 made-up English and Arabic HR questions: every answer was right and took
        # 0.3-1.1 s. "low" once refused an Arabic question in English; "medium" kept to the language.
        chat=Job("openai/gpt-oss-120b", {"reasoning_effort": "medium"}),
        helper=Job("qwen/qwen3.8-27b", {"reasoning_effort": "none"}),
        analysis=Job("openai/gpt-oss-20b", {"reasoning_effort": "low"}),
    ),
}


def _select() -> Provider:
    name = os.getenv("LLM_PROVIDER", "").strip().lower() or "openrouter"
    if name not in PROVIDERS:
        raise RuntimeError(f"LLM_PROVIDER={name!r} is not supported; use one of: {', '.join(PROVIDERS)}")
    # OpenRouter without a key keeps failing per request, as before; a chosen Groq must have one.
    if name != "openrouter" and not os.getenv(PROVIDERS[name].key_name):
        raise RuntimeError(f"LLM_PROVIDER={name} needs {PROVIDERS[name].key_name} in the environment")
    return PROVIDERS[name]


provider = _select()


def make_client(timeout: float, max_retries: int) -> OpenAI:
    return OpenAI(base_url=provider.base_url, api_key=os.getenv(provider.key_name), timeout=timeout,
                  max_retries=max_retries)
