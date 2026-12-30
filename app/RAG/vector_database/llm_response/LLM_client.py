from app.llm_provider import make_client

# The only retry layer for chat answers: the SDK retries connection errors, timeouts, 408/409/429
# and 5xx with backoff (honouring Retry-After). OpenRouter already falls back across the models in
# app/llm_provider.py. Worst case per question: 2 attempts x 30 s, instead of the 9 x 60 s that the
# SDK retries nested inside call_llm's own retry loop used to allow. The slowest answer recorded
# in `conversations` took 15.8 s.
LLM_TIMEOUT_SECONDS = 30.0
LLM_MAX_RETRIES = 1

client = make_client(timeout=LLM_TIMEOUT_SECONDS, max_retries=LLM_MAX_RETRIES)
