"""
Google and Microsoft sign-in (Max plan)
=======================================

People sign in with their work Google or Microsoft account through Supabase Auth (OAuth with
PKCE). Admins can let anyone with a verified email at the company's domain join as an employee,
and can require members to sign in this way (app/auth/sso_policy.py has the rules).

The flow:
  1. The sign-in page makes a random code verifier, keeps it in the tab's sessionStorage, and asks
     ``POST /auth/sso/start`` for the provider's address, sending only the verifier's SHA-256 (the
     code challenge).
  2. Supabase sends the person to Google or Microsoft, then back to APP_BASE_URL/auth/callback?code=…
  3. That page sends the code and its verifier to ``POST /auth/sso/complete``, which exchanges them for
     a Supabase session and finds the person's workspace: their own account, else a pending
     invitation for their email, else the company that lets their email domain join. Anyone else is
     refused, and the sign-in account Supabase just made for them is deleted, so it never stands in
     the way of a later invitation.

Only an email that Google or Microsoft confirmed (``identity_data.email_verified`` on the linked
identity) is trusted to match an invitation or a domain.

Setup: turn the providers on in Supabase and list them in SSO_PROVIDERS (docs/SSO_SETUP.md).
"""
import logging
import re
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import audit
from app.auth import sso_policy
from app.auth.token_verifier import ISSUER
from app.auth.user_auth import caller_profile, require_admin
from app.database.crud import departments_crud, sso_crud
from app.database.crud.invitation_crud import mark_as_accepted
from app.database.crud.users_crud import create_invited_user, get_user_by_id
from app.features.invitation.routes import APP_BASE_URL
from app.plans import SSO
from app.rate_limit import limit_auth
from app.supabase_client_package.supabase_connection import Supabase_admin, session_auth_client
from app.usage_limits import company_plan, ensure_feature, ensure_room_to_join, limits_enabled

logger = logging.getLogger(__name__)
sso_router = APIRouter(tags=["auth"])

CALLBACK_PATH = "/auth/callback"

# RFC 7636: verifiers are 43-128 characters; an S256 challenge is 43 base64url characters.
_CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43,128}$")
_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")

_EXPIRED = "This sign-in didn't complete in time or was already used. Please try again."
_NOT_SET_UP = "Signing in with this provider isn't set up on this server."


class StartRequest(BaseModel):
    provider: str = Field(max_length=20)
    code_challenge: str = Field(max_length=128)


class CompleteRequest(BaseModel):
    code: str = Field(min_length=1, max_length=200)
    code_verifier: str = Field(max_length=128)


class SsoSettings(BaseModel):
    sso_required: bool
    sso_domain: str | None = Field(None, max_length=253)


def _refusal(status: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


# -- public: sign in ----------------------------------------------------------------------------

@sso_router.get("/auth/sso/providers")
def providers():
    """Which buttons the sign-in page shows: [{"id": "google", "name": "Google"}, ...]."""
    return {"providers": [{"id": p, "name": sso_policy.PROVIDER_NAMES[p]} for p in sso_policy.enabled_providers()]}


def authorize_url(provider: str, code_challenge: str) -> str:
    params = {
        "provider": provider,
        "redirect_to": f"{APP_BASE_URL}{CALLBACK_PATH}",
        "code_challenge": code_challenge,
        "code_challenge_method": "s256",
    }
    if provider == "azure":
        params["scopes"] = "email"  # Supabase's Azure provider needs it to get the email address
    return f"{ISSUER}/authorize?{urlencode(params)}"


@sso_router.post("/auth/sso/start", dependencies=[Depends(limit_auth)])
def start(body: StartRequest):
    provider = body.provider.strip().lower()
    if provider not in sso_policy.enabled_providers():
        raise HTTPException(status_code=404, detail=_NOT_SET_UP)
    if not _CHALLENGE.match(body.code_challenge):
        raise HTTPException(status_code=422, detail="Invalid sign-in request.")
    return {"url": authorize_url(provider, body.code_challenge)}


def _confirmed_identity(user_id: str, email: str) -> dict | None:
    """The Google or Microsoft identity that confirmed this account's email, most recently used first."""
    for identity in sso_crud.verified_identities(user_id):
        if identity["email"] == email:
            return identity
    return None


def _full_name(user, email: str) -> str:
    metadata = getattr(user, "user_metadata", None) or {}
    name = " ".join(str(metadata.get("full_name") or metadata.get("name") or "").split())
    return (name or email.split("@")[0])[:100]


def _plan_allows_sso(company_id: str) -> bool:
    if not limits_enabled():
        return True
    try:
        return company_plan(company_id).has(SSO)
    except Exception:
        logger.exception("Plan unavailable for company %s; allowing Google/Microsoft sign-in", company_id)
        return True


def _join(user, email: str, company_id: str, role: str, phone: str | None, via: str, method: str) -> dict:
    ensure_room_to_join(company_id)
    if not create_invited_user(user_id=user.id, company_id=company_id, full_name=_full_name(user, email),
                               email=email, role=role, phone=phone):
        raise HTTPException(status_code=500, detail="Your account couldn't be set up. Please try again.")
    profile = get_user_by_id(user.id)
    audit.record(profile, "member.joined", target_type="member", target_id=user.id,
                 target_label=audit.member_label(profile), details={"via": via, "method": method, "role": role})
    return profile


def _join_by_invitation(user, email: str, invitation: dict, method: str) -> dict:
    company_id = invitation["company_id"]
    if not _plan_allows_sso(company_id):
        raise _refusal(403, "sso_unavailable",
                       "This workspace's plan doesn't include Google and Microsoft sign-in. "
                       "Use the link in your invitation email to create a password.")
    ensure_room_to_join(company_id)
    if not create_invited_user(user_id=user.id, company_id=company_id, full_name=_full_name(user, email),
                               email=email, role=invitation["role"], phone=invitation["phone"]):
        raise HTTPException(status_code=500, detail="Your account couldn't be set up. Please try again.")
    # Claims the invitation only if it is still pending, so a revoke that landed meanwhile wins.
    if not mark_as_accepted(token_hash=invitation["token_hash"]):
        sso_crud.remove_profile(user.id)
        raise _refusal(400, "invitation_used",
                       "This invitation is no longer valid. Ask your workspace administrator for a new one.")
    try:
        departments_crud.join_invitation_departments(invitation["token_hash"], user.id)
    except Exception:
        logger.exception("Could not add invited user %s to the invitation's departments", user.id)
    profile = get_user_by_id(user.id)
    audit.record(profile, "member.joined", target_type="member", target_id=user.id,
                 target_label=audit.member_label(profile),
                 details={"via": "invitation", "method": method, "role": invitation["role"]})
    return profile


def _workspace_for(user, email: str, method: str) -> tuple[dict, str | None]:
    """(the person's users row, how they joined just now or None). Raises the refusal otherwise."""
    profile = get_user_by_id(user.id)
    if profile:
        if not _plan_allows_sso(profile["company_id"]):
            raise _refusal(403, "sso_unavailable",
                           "Your workspace's plan doesn't include Google and Microsoft sign-in. Sign in with "
                           "your email and password, or use “Forgot password” to set one.")
        return profile, None

    invitation = sso_crud.pending_invitation(email)
    if invitation:
        return _join_by_invitation(user, email, invitation, method), "invitation"

    domain = sso_policy.email_domain(email)
    company = sso_crud.company_for_domain(domain) if domain else None
    if (company and _plan_allows_sso(company["company_id"])
            and not sso_crud.rejoining_blocked(company["company_id"], email)):
        return _join(user, email, company["company_id"], "employee", None, "domain", method), "domain"

    raise _refusal(403, "no_workspace",
                   f"No workspace has invited {email} yet. Ask your administrator for an invitation.", email=email)


def _discard(session, user_id: str) -> None:
    """After a refusal: ends the session that was just made and, when the sign-in account was made by
    this very sign-in (no profile, no password), deletes it."""
    try:
        Supabase_admin.auth.admin.sign_out(session.access_token, "local")
    except Exception:
        logger.warning("Could not end the refused Google/Microsoft session of %s", user_id)
    try:
        if get_user_by_id(user_id) is None and sso_crud.only_sso_identities(user_id):
            Supabase_admin.auth.admin.delete_user(user_id)
    except Exception:
        logger.exception("Could not delete the sign-in account of refused user %s", user_id)


@sso_router.post("/auth/sso/complete", dependencies=[Depends(limit_auth)])
def complete(body: CompleteRequest):
    if not _VERIFIER.match(body.code_verifier):
        raise HTTPException(status_code=422, detail="Invalid sign-in request.")
    try:
        response = session_auth_client().exchange_code_for_session(
            {"auth_code": body.code, "code_verifier": body.code_verifier})
    except Exception as e:
        logger.info("Google/Microsoft sign-in code rejected: %s", type(e).__name__)
        raise HTTPException(status_code=400, detail=_EXPIRED)
    session, user = response.session, response.user
    if not session or not user:
        raise HTTPException(status_code=400, detail=_EXPIRED)

    email = (user.email or "").strip().lower()
    try:
        identity = _confirmed_identity(user.id, email) if email else None
        if identity is None:
            raise _refusal(403, "unverified_email",
                           "Google or Microsoft didn't confirm the email address of this account, so it can't be "
                           "used to sign in. Use your work account, or sign in with your email and password.")
        method = sso_policy.METHODS[identity["provider"]]
        profile, joined = _workspace_for(user, email, method)
    except HTTPException:
        _discard(session, user.id)
        raise
    except Exception:
        logger.exception("Google/Microsoft sign-in failed for user %s", user.id)
        _discard(session, user.id)
        raise HTTPException(status_code=500, detail="Unable to complete sign in.")

    audit.record(profile, "auth.signed_in", details={"method": method})
    return {
        "success": True,
        "message": f"Welcome {profile['full_name'] or email}",
        "user_id": user.id,
        "access_token": session.access_token,
        "refresh_token": session.refresh_token,
        "joined": joined,
    }


# -- password sign-in and invitations -----------------------------------------------------------

def password_blocked(profile: dict | None) -> bool:
    """Whether this person's company requires Google or Microsoft instead of a password."""
    company_id = (profile or {}).get("company_id")
    if not company_id or profile.get("role") == "admin":
        return False
    try:
        settings = sso_crud.company_settings(company_id)
    except Exception:
        # Every request checks the rule again (app/auth/user_auth.py), so this one may let it pass.
        logger.exception("Could not read the sign-in settings of company %s", company_id)
        return False
    return bool(settings) and sso_policy.required_for(profile["role"], settings["plan"], settings["sso_required"])


def invitation_options(company_id: str, role: str) -> dict:
    """How an invitation can be accepted: {"available": Google/Microsoft can be used, "required": only them}."""
    try:
        settings = sso_crud.company_settings(company_id)
    except Exception:
        logger.exception("Could not read the sign-in settings of company %s", company_id)
        settings = None
    providers = sso_policy.enabled_providers()
    available = bool(providers) and bool(settings) and _plan_allows_sso(company_id)
    required = available and sso_policy.required_for(role, settings["plan"], settings["sso_required"])
    return {"available": available, "required": required}


# -- admin settings -----------------------------------------------------------------------------

def _admin(current_user) -> dict:
    profile = caller_profile(current_user, get_user_by_id)
    if not profile:
        raise HTTPException(status_code=404, detail="User not found.")
    return profile


def _verified_domains(user_id: str) -> list[str]:
    """Work domains the admin proved they have an account at, by signing in with it."""
    domains = {sso_policy.email_domain(i["email"]) for i in sso_crud.verified_identities(user_id)}
    return sorted(d for d in domains if d and not sso_policy.is_public_domain(d))


def _settings_response(settings: dict, admin_id: str) -> dict:
    return {
        "providers": [{"id": p, "name": sso_policy.PROVIDER_NAMES[p]} for p in sso_policy.enabled_providers()],
        "sso_required": bool(settings["sso_required"]),
        "sso_domain": settings["sso_domain"],
        "verified_domains": _verified_domains(admin_id),
        "plan_allows": _plan_allows_sso(settings["company_id"]),
    }


@sso_router.get("/company/sso")
def get_settings(current_user=Depends(require_admin)):
    """Readable on every plan, so a company that left Max still sees what it had turned on."""
    admin = _admin(current_user)
    settings = sso_crud.company_settings(admin["company_id"])
    if not settings:
        raise HTTPException(status_code=404, detail="Company not found.")
    return _settings_response(settings, admin["user_id"])


@sso_router.put("/company/sso")
def save_settings(body: SsoSettings, current_user=Depends(require_admin)):
    """Turning things on needs the Max plan; turning them off works on any plan."""
    admin = _admin(current_user)
    company_id = admin["company_id"]
    current = sso_crud.company_settings(company_id)
    if not current:
        raise HTTPException(status_code=404, detail="Company not found.")

    domain = None
    if body.sso_domain and body.sso_domain.strip():
        domain = sso_policy.clean_domain(body.sso_domain)
        if domain is None:
            raise HTTPException(status_code=422, detail="Enter a domain such as yourcompany.com.")
        if sso_policy.is_public_domain(domain):
            raise HTTPException(status_code=422, detail="Anyone can get an address at this domain. Enter your company's own domain.")
    turning_on = (body.sso_required and not current["sso_required"]) or (domain and domain != current["sso_domain"])
    if turning_on:
        ensure_feature(company_id, SSO)
        if not sso_policy.enabled_providers():
            raise HTTPException(status_code=409, detail="Google and Microsoft sign-in aren't set up on this server yet.")
    if domain and domain != current["sso_domain"] and domain not in _verified_domains(admin["user_id"]):
        raise HTTPException(status_code=422, detail={
            "code": "domain_unverified",
            "message": f"Sign in once with your Google or Microsoft account at {domain} to show that it's your "
                       "company's domain, then try again.",
            "domain": domain,
        })
    try:
        saved = sso_crud.save_settings(company_id, body.sso_required, domain)
    except sso_crud.DomainTaken:
        raise HTTPException(status_code=409, detail="Another workspace already uses this domain.")
    if not saved:
        raise HTTPException(status_code=404, detail="Company not found.")
    if (saved["sso_required"], saved["sso_domain"]) != (current["sso_required"], current["sso_domain"]):
        audit.record(admin, "company.sso_changed", target_type="company", target_id=company_id,
                     target_label=saved["company_name"],
                     details={"sso_required": saved["sso_required"], "sso_domain": saved["sso_domain"],
                              "was": {"sso_required": current["sso_required"], "sso_domain": current["sso_domain"]}})
    return _settings_response(saved, admin["user_id"])
