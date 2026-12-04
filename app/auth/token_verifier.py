"""Local verification of Supabase access tokens.

Every authenticated request used to ask Supabase Auth over HTTPS whether its token was valid
(~330 ms from the dev machine). Supabase signs access tokens with an asymmetric key (ES256 for
this project) whose public half it publishes at ``/auth/v1/.well-known/jwks.json``, so the
signature, issuer, audience, expiry and claims can be checked here.

A valid signature only proves the token was issued; it says nothing about whether the session
behind it still exists. Callers must still check the session in the database (see
``app.auth.user_auth``), which is what keeps logout and user deletion effective immediately.

Tokens this module can't check locally (a symmetric HS256 token, no key ID, or a key ID that
isn't in the published keys even after a refresh) are verified by Supabase, as before.
Tokens are never logged.
"""
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field

import httpx
import jwt
from jwt import PyJWK

from app.supabase_client_package.supabase_connection import SUPABASE_URL, Supabase_client

logger = logging.getLogger(__name__)

ISSUER = f"{(SUPABASE_URL or '').rstrip('/')}/auth/v1"
AUDIENCE = "authenticated"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
ASYMMETRIC_ALGORITHMS = frozenset({"ES256", "RS256"})
REQUIRED_CLAIMS = ["exp", "iat", "sub", "aud", "iss", "role", "session_id"]
CLOCK_SKEW_SECONDS = 30
JWKS_TTL_SECONDS = 600
# A token with an unknown key ID triggers a key refresh at most this often, so forged tokens
# can't make every request fetch the keys (they fall back to Supabase verification instead).
JWKS_MIN_REFRESH_SECONDS = 30


class InvalidToken(Exception):
    """The access token is not acceptable. The message is a short reason, never the token."""


@dataclass(frozen=True)
class VerifiedToken:
    user_id: str
    session_id: str
    email: str | None = None
    verified_locally: bool = True
    claims: dict = field(default_factory=dict, repr=False, compare=False)


def _fetch_jwks() -> dict:
    response = httpx.get(JWKS_URL, timeout=5.0)
    response.raise_for_status()
    return response.json()


class JWKSCache:
    """Signing keys by key ID, refreshed every JWKS_TTL_SECONDS and, for an unknown key ID (key
    rotation), at most every JWKS_MIN_REFRESH_SECONDS."""

    def __init__(self, fetch=_fetch_jwks, clock=time.monotonic):
        self._fetch, self._clock = fetch, clock
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at = None
        self._last_attempt = None
        self._lock = threading.Lock()

    def get(self, kid: str) -> PyJWK | None:
        with self._lock:
            now = self._clock()
            fresh = self._fetched_at is not None and now - self._fetched_at < JWKS_TTL_SECONDS
            if fresh and kid in self._keys:
                return self._keys[kid]
            may_refresh = self._last_attempt is None or now - self._last_attempt >= JWKS_MIN_REFRESH_SECONDS
            if may_refresh:
                self._refresh(now)
            return self._keys.get(kid)

    def _refresh(self, now: float) -> None:
        self._last_attempt = now
        try:
            document = self._fetch()
        except Exception as exc:
            logger.warning("Could not fetch the auth signing keys (%s); keeping %d cached key(s)",
                           type(exc).__name__, len(self._keys))
            return
        keys = {}
        for entry in document.get("keys", []):
            if entry.get("use", "sig") != "sig" or entry.get("alg") not in ASYMMETRIC_ALGORITHMS or not entry.get("kid"):
                continue
            try:
                keys[entry["kid"]] = PyJWK(entry)
            except Exception:
                logger.warning("Ignoring an unusable signing key (kid %s)", entry.get("kid"))
        self._keys, self._fetched_at = keys, now


_jwks = JWKSCache()


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


def _checked(claims: dict, verified_locally: bool) -> VerifiedToken:
    if claims.get("role") != "authenticated" or claims.get("is_anonymous") is True:
        raise InvalidToken("not a signed-in user's token")
    if not _is_uuid(claims.get("sub")) or not _is_uuid(claims.get("session_id")):
        raise InvalidToken("malformed subject or session")
    return VerifiedToken(
        user_id=str(claims["sub"]),
        session_id=str(claims["session_id"]),
        email=claims.get("email"),
        verified_locally=verified_locally,
        claims=claims,
    )


def _verify_remotely(token: str) -> VerifiedToken:
    """Supabase verifies the token (signature, expiry and that its session still exists)."""
    try:
        response = Supabase_client.auth.get_user(token)  # stateless: the token is passed explicitly
    except Exception as exc:
        raise InvalidToken(f"rejected by Supabase ({type(exc).__name__})") from None
    if not response or not response.user:
        raise InvalidToken("rejected by Supabase")
    # Safe to read without checking the signature: Supabase just accepted this exact token.
    claims = jwt.decode(token, options={"verify_signature": False})
    if str(claims.get("sub")) != str(response.user.id):
        raise InvalidToken("subject mismatch")
    return _checked(claims, verified_locally=False)


def verifies_locally(token: str, jwks: JWKSCache | None = None) -> bool:
    """True only when the token passes every local check. Never asks Supabase, so it is cheap
    (~0.3 ms) and can't double a remote verification. Not a substitute for get_current_user: it
    doesn't check the session."""
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") not in ASYMMETRIC_ALGORITHMS or not header.get("kid"):
            return False
        key = (jwks or _jwks).get(header["kid"])
        if key is None or key.algorithm_name != header["alg"]:
            return False
        claims = jwt.decode(token, key.key, algorithms=[key.algorithm_name], audience=AUDIENCE, issuer=ISSUER,
                            leeway=CLOCK_SKEW_SECONDS, options={"require": REQUIRED_CLAIMS})
        _checked(claims, verified_locally=True)
        return True
    except Exception:
        return False


def verify_access_token(token: str, jwks: JWKSCache | None = None) -> VerifiedToken:
    jwks = jwks or _jwks
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError:
        raise InvalidToken("malformed token") from None

    alg, kid = header.get("alg"), header.get("kid")
    if alg in ASYMMETRIC_ALGORITHMS and kid:
        key = jwks.get(kid)
        if key is not None:
            # The key decides the algorithm, never the token: no HS256/none confusion.
            if key.algorithm_name != alg:
                raise InvalidToken("algorithm does not match the signing key")
            try:
                claims = jwt.decode(
                    token,
                    key.key,
                    algorithms=[key.algorithm_name],
                    audience=AUDIENCE,
                    issuer=ISSUER,
                    leeway=CLOCK_SKEW_SECONDS,
                    options={"require": REQUIRED_CLAIMS},
                )
            except jwt.InvalidTokenError as exc:
                raise InvalidToken(type(exc).__name__) from None
            return _checked(claims, verified_locally=True)

    # HS256, no key ID, or a key ID Supabase hasn't published (even after a refresh).
    return _verify_remotely(token)
