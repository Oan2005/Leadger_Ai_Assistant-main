"""Shared setup for tests that must never reach a real service. Import it before any `app` module.

Every credential the app reads is pinned to a dummy value here, before the app's own
`load_dotenv()` calls run (they never override variables that are already set), so the real
`.env` (production database, Pinecone, OpenRouter) is never used. The database URL points at
TEST_DATABASE_URL when the DB suite is running, and at a closed local port otherwise, so an
accidental query fails fast instead of touching anything.

Heavy or networked modules (Pinecone client, the embedding model, Docling) are replaced with
stubs unless another suite already imported them; tests patch the names they exercise.
"""
import os
import sys
import types
from unittest import mock

os.environ.update({
    "DATABASE_URL": os.environ.get("TEST_DATABASE_URL") or "postgresql://nobody:none@127.0.0.1:9/none",
    "SUPABASE_URL": "http://127.0.0.1:9",
    "SUPABASE_KEY": "test-anon-key",
    "SUPABASE_SERVICE_ROLE_KEY": "test-service-key",
    "PINECONE_API_KEY": "test-pinecone-key",
    "OPENAI_API_KEY": "test-openai-key",
    "OPENROUTER_API_KEY": "test-openai-key",
    # The default provider, whatever the real .env chooses; tests/test_llm_provider.py covers both.
    "LLM_PROVIDER": "openrouter",
    "GROQ_API_KEY": "test-groq-key",
    "SMTP_USER": "",
    "SMTP_PASSWORD": "",
    # Every test signs in as the same few users; app/rate_limit.py is tested on its own.
    "RATE_LIMITS_ENABLED": "false",
    # Plan limits (daily questions, members) are tested on their own in tests/test_plans*.py.
    "PLAN_LIMITS_ENABLED": "false",
    # No background email thread in tests; tests/test_notifications*.py call runner.run_due() directly.
    "SCHEDULED_EMAILS_ENABLED": "false",
    # No approved-answer lookups (a database query) in chat tests; tests of the feature turn it on.
    "APPROVED_ANSWERS_ENABLED": "false",
    # No audit log writes (a database query) from other features' tests; tests/test_audit*.py turn it on.
    "AUDIT_LOG_ENABLED": "false",
    # No Google/Microsoft sign-in buttons unless a test turns them on.
    "SSO_PROVIDERS": "",
    # Slack is off unless a test turns it on.
    "SLACK_CLIENT_ID": "",
    "SLACK_CLIENT_SECRET": "",
    "SLACK_SIGNING_SECRET": "",
    "SLACK_TOKEN_KEY": "",
})


import importlib  # noqa: E402

# Hard guard: tests may only open real connections to this machine. Supabase, Pinecone and the
# JWKS fetch use httpx; the OpenAI SDK (3.x) uses its own copy, httpx2. Both packages' real
# transports are wrapped, so a test that forgets a mock fails with ConnectError instead of
# reaching OpenRouter or a production service. MockTransport and ASGITransport are separate
# classes and keep working.
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _guard(package):
    sync_real = package.HTTPTransport.handle_request
    async_real = package.AsyncHTTPTransport.handle_async_request

    def local_only(self, request):
        if request.url.host not in _LOCAL_HOSTS:
            raise package.ConnectError(f"tests may not connect to {request.url.host}", request=request)
        return sync_real(self, request)

    async def local_only_async(self, request):
        if request.url.host not in _LOCAL_HOSTS:
            raise package.ConnectError(f"tests may not connect to {request.url.host}", request=request)
        return await async_real(self, request)

    package.HTTPTransport.handle_request = local_only
    package.AsyncHTTPTransport.handle_async_request = local_only_async


GUARDED_HTTP_PACKAGES = []
for _name in ("httpx", "httpx2"):
    try:
        _guard(importlib.import_module(_name))
        GUARDED_HTTP_PACKAGES.append(_name)
    except ImportError:
        pass


def _stub(name: str, **attrs) -> types.ModuleType:
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    return sys.modules.setdefault(name, module)


_stub(
    "app.RAG.vector_database.pinecone_client",
    pc=mock.MagicMock(),
    index=mock.MagicMock(),
    create_namespace=mock.MagicMock(return_value=True),
    namespace_exists=mock.MagicMock(return_value=False),
    connect_to_namespace=mock.MagicMock(),
)
_stub(
    "app.RAG.embedding.embedding_model",
    EMBEDDING_MODEL_NAME="test-embedding-model",
    encoder_model=mock.MagicMock(),
    embedd_chunks=mock.MagicMock(),
)
_stub("app.RAG.chunking.Parse_Documents", Parse_Doc_for_Rag=mock.MagicMock())
_stub("app.RAG.ingestion.extraction_process", extract_to_objects=mock.MagicMock())


def without_turn_id(payload: dict) -> dict:
    """A chat response or done event without its per-turn ``conversation_id``, which must be a UUID
    (it is random, so exact-match assertions compare the rest)."""
    import uuid as _uuid
    payload = dict(payload)
    _uuid.UUID(payload.pop("conversation_id"))
    return payload
