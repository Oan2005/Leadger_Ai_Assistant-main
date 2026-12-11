"""OpenRouter client and settings for conversation analysis (app/analysis/conversation_analysis.py).

Analysis runs in the background after each answer, on the same pool that stores conversations, so
it must be quick and bounded.

Model: compared 2026-12-11 on the 38 stored conversations, each analysed twice
(scratchpad analysis_eval). google/gemini-2.5-flash-lite: valid JSON 76/76, p50 0.64 s, same topic
on re-run 36/38 and same flags 38/38. openai/gpt-oss-20b (used before): valid 76/76, p50 4.5 s
(10-12 s seen), same topic 27/38. gpt-oss-20b stays as OpenRouter's fallback.
"""
import os

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

# The same key as chat answers. This used to read OPENROUTE_API_KEY, which no environment sets: it
# only worked because the SDK falls back to OPENAI_API_KEY when api_key is None.
client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=os.getenv("OPENAI_API_KEY"),
    timeout=30.0,
    max_retries=1,
)

MODEL = os.getenv("ANALYSIS_MODEL", "google/gemini-2.5-flash-lite")
EXTRA_BODY = {"models": [MODEL, "openai/gpt-oss-20b"]}
# Without a cap OpenRouter reserves the model's full output limit (65,535 tokens) per request and
# rejects it with 402 once the account balance can't cover that, which silently stopped analysis.
# The JSON is ~60 tokens; the headroom is for the reasoning fallback.
MAX_TOKENS = 1000
