from openai import OpenAI
import os
from dotenv import load_dotenv
load_dotenv()

# The only retry layer for chat answers: the SDK retries connection errors, timeouts, 408/409/429
# and 5xx with backoff (honouring Retry-After). OpenRouter already falls back across the models in
# LLM._EXTRA_BODY. Worst case per question: 2 attempts x 30 s, instead of the 9 x 60 s that the
# SDK retries nested inside call_llm's own retry loop used to allow. The slowest answer recorded
# in `conversations` took 15.8 s.
LLM_TIMEOUT_SECONDS = 30.0
LLM_MAX_RETRIES = 1

client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=os.environ.get("OPENAI_API_KEY"),
    max_retries=LLM_MAX_RETRIES,
    timeout=LLM_TIMEOUT_SECONDS,
)
