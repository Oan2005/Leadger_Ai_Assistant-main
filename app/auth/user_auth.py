import logging
from dataclasses import dataclass, field

from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from app.auth import sso_policy
from app.auth.token_verifier import InvalidToken, verify_access_token
from app.database.crud.session_crud import load_request_context
from app.database.crud.users_crud import get_user_by_id
from app.services.main_logics import get_user_role

logger = logging.getLogger(__name__)
security = HTTPBearer()

_INVALID_TOKEN = "Invalid or expired token"
_AUTH_UNAVAILABLE = "Sign-in can't be checked right now. Please try again."


@dataclass(frozen=True)
class AuthenticatedUser:
    """The caller, built for this request alone from its own token and one database read. It is
    never cached or shared between requests, so a role change, removal or logout applies to the
    very next request. Routes read ``.id`` as they did with the Supabase ``User`` it replaces."""
    id: str
    session_id: str
    email: str | None = None
    namespace: str | None = None
    _profile: dict | None = field(default=None, repr=False)

    @property
    def company_id(self):
        return self._profile["company_id"] if self._profile else None

    @property
    def role(self):
        return self._profile["role"] if self._profile else None

    def profile(self) -> dict | None:
        """The same dict get_user_by_id(self.id) returns (a copy), or None without a profile."""
        return dict(self._profile) if self._profile else None


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security)
) -> AuthenticatedUser:
    try:
        token = verify_access_token(credentials.credentials)
    except InvalidToken as e:
        logger.info("Rejected access token: %s", e)
        raise HTTPException(status_code=401, detail=_INVALID_TOKEN)
    except Exception as e:
        logger.warning("Access token check failed: %s", type(e).__name__)
        raise HTTPException(status_code=401, detail=_INVALID_TOKEN)

    # Signature checks can't see logout or deletion; the session table can. The same query
    # returns the caller's profile and company, so routes and guards need no further lookups.
    try:
        context = load_request_context(token.user_id, token.session_id)
    except Exception as e:
        logger.warning("Session check failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail=_AUTH_UNAVAILABLE)
    if context is None:
        logger.info("Rejected access token: session ended")
        raise HTTPException(status_code=401, detail=_INVALID_TOKEN)

    # The company requires Google or Microsoft sign-in (Max plan): a session started with a password
    # stops working at once, including one from before the setting was turned on.
    profile = context["profile"]
    if (profile and sso_policy.required_for(profile["role"], context.get("plan"), context.get("sso_required"))
            and not sso_policy.signed_in_with_sso(token.claims)):
        raise HTTPException(status_code=403, detail={"code": "sso_required", "message": sso_policy.SSO_REQUIRED_MESSAGE})

    return AuthenticatedUser(
        id=token.user_id,
        session_id=token.session_id,
        email=token.email,
        namespace=context["namespace"],
        _profile=context["profile"],
    )


def caller_profile(current_user, lookup=None) -> dict | None:
    """The caller's own users row (get_user_by_id's dict), from this request's context when
    available. ``lookup`` is used for callers that aren't an AuthenticatedUser (test overrides)."""
    if isinstance(current_user, AuthenticatedUser):
        return current_user.profile()
    return (lookup or get_user_by_id)(current_user.id)


def _role_of(current_user):
    if isinstance(current_user, AuthenticatedUser):
        return current_user.role
    return get_user_role(current_user.id)


def require_admin(current_user=Depends(get_current_user)):
    role = _role_of(current_user)
    if role != "admin":
        raise HTTPException(
            status_code=403,
            detail="You are not allowed to perform this operation",
        )
    return current_user


def require_hr(current_user=Depends(get_current_user)):
    role = _role_of(current_user)
    if role != "hr":
        raise HTTPException(
            status_code=403,
            detail="You are not allowed to perform this operation",
        )
    return current_user


def require_hr_admin(current_user=Depends(get_current_user)):
    role = _role_of(current_user)
    if role not in ("hr", "admin"):
        raise HTTPException(
            status_code=403,
            detail="You are not allowed to perform this operation",
        )
    return current_user
