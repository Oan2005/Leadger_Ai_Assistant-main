from supabase import create_client, Client, ClientOptions
from supabase._sync.auth_client import SyncSupabaseAuthClient
from dotenv import load_dotenv
import httpx
import os
# load .env keys
load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")


def _server_options() -> ClientOptions:
    """These clients are shared by every request in the process, so they must never hold a
    user's session. With the defaults, each sign-in stored that user's session on the shared
    client and started a timer that refreshed it in the background (rotating the user's refresh
    token behind the browser's back), and a bare ``auth.sign_out()`` revoked whichever session
    was stored last, which belongs to another user."""
    return ClientOptions(auto_refresh_token=False, persist_session=False)


Supabase_client: Client = create_client(
    supabase_url=os.getenv('SUPABASE_URL'),
    supabase_key=os.getenv('SUPABASE_KEY'),
    options=_server_options(),
)

Supabase_admin = create_client(
    SUPABASE_URL,
    SUPABASE_SERVICE_ROLE_KEY,
    options=_server_options(),
)

# The anon client's auth URL and headers as created, before anything could change them.
_AUTH_URL = Supabase_client.auth._url
_AUTH_HEADERS = dict(Supabase_client.auth._headers)

# Every auth call that returns a user's session. On a shared client each of them stores that
# session, and the resulting SIGNED_IN event even writes the user's access token into the shared
# client's own Authorization header. They are refused on the shared clients below; use
# session_auth_client() instead.
_SESSION_METHODS = (
    "sign_in_with_password", "sign_in_with_otp", "sign_in_with_oauth", "sign_in_with_id_token",
    "sign_in_with_sso", "sign_in_anonymously", "sign_up", "verify_otp", "refresh_session",
    "set_session", "exchange_code_for_session", "initialize", "initialize_from_storage",
    "initialize_from_url", "link_identity", "reauthenticate", "sign_out",
    "_save_session", "_call_refresh_token",
)


class SharedClientSessionError(RuntimeError):
    """A session-creating auth call was made on a client that every request shares."""


def _refuse(name: str):
    def method(*args, **kwargs):
        raise SharedClientSessionError(
            f"auth.{name}() would keep a user's session on a client shared by every request; "
            "use session_auth_client() for sign-in, sign-up and token refresh, and "
            "auth.admin.sign_out(<the caller's token>) to log out."
        )
    return method


def _forbid_user_sessions(client: Client) -> None:
    for name in _SESSION_METHODS:
        setattr(client.auth, name, _refuse(name))


_forbid_user_sessions(Supabase_client)
_forbid_user_sessions(Supabase_admin)


class _SharedTransport(httpx.BaseTransport):
    """Lets each throwaway auth client reuse one connection pool. Closing a client must not close
    the pool the others are using, so close() is a no-op here."""

    def __init__(self, inner: httpx.BaseTransport):
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        return self._inner.handle_request(request)

    def close(self) -> None:
        pass


_auth_transport = httpx.HTTPTransport(http2=True)


def session_auth_client() -> SyncSupabaseAuthClient:
    """A new auth client for one sign-in, sign-up or token refresh. The session it receives belongs
    to that call alone and is dropped with the client; nothing is shared between requests except
    pooled connections (each client has its own cookie jar)."""
    http_client = httpx.Client(
        transport=_SharedTransport(_auth_transport),
        follow_redirects=True,
        timeout=httpx.Timeout(10.0),
    )
    return SyncSupabaseAuthClient(
        url=_AUTH_URL,
        headers=dict(_AUTH_HEADERS),
        auto_refresh_token=False,
        persist_session=False,
        http_client=http_client,
    )
