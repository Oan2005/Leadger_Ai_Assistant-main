"""The rules of Google and Microsoft sign-in, without any route or database code, so the token check
(app/auth/user_auth.py) can apply them. The sign-in flow itself is app/auth/sso.py."""
import os
import re

from app import usage_limits
from app.plans import SSO, get_plan

# Supabase's provider names, and what people call them.
PROVIDER_NAMES = {"google": "Google", "azure": "Microsoft"}
# How the audit log names each way of signing in.
METHODS = {"google": "google", "azure": "microsoft"}

# Supabase's names (the token's ``amr`` claim) for a session started by Google, Microsoft or SAML.
_SSO_METHODS = frozenset({"oauth", "sso/saml"})

SSO_REQUIRED_MESSAGE = "Your workspace signs in with Google or Microsoft. Use one of those buttons to sign in."


def enabled_providers() -> list[str]:
    """The providers turned on for this server (SSO_PROVIDERS, e.g. "google,azure"), in that order.
    Each must also be set up in Supabase (docs/SSO_SETUP.md)."""
    wanted = [p.strip().lower() for p in os.getenv("SSO_PROVIDERS", "").split(",")]
    return [p for p in dict.fromkeys(wanted) if p in PROVIDER_NAMES]


def signed_in_with_sso(claims: dict | None) -> bool:
    """Whether the access token's session was started by Google, Microsoft or SAML (not a password).
    The claim survives token refreshes."""
    for entry in (claims or {}).get("amr") or ():
        method = entry.get("method") if isinstance(entry, dict) else entry
        if method in _SSO_METHODS:
            return True
    return False


def required_for(role: str | None, plan_key: str | None, sso_required: bool | None) -> bool:
    """Whether this person must sign in with Google or Microsoft. Admins never must, so a provider
    outage or a mistake in its setup can't lock everyone out; and the rule only applies while the
    plan includes the feature, so a downgrade unlocks passwords again."""
    if not sso_required or role == "admin":
        return False
    if not usage_limits.limits_enabled():
        return True
    return get_plan(plan_key).has(SSO)


# -- email domains ------------------------------------------------------------------------------

_DOMAIN = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
# Anyone can get an address at these, so they can never mean "works at this company".
_PUBLIC_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com", "passport.com",
    "yahoo.com", "ymail.com", "rocketmail.com", "icloud.com", "me.com", "mac.com", "aol.com", "proton.me",
    "protonmail.com", "pm.me", "gmx.com", "gmx.net", "gmx.de", "mail.com", "yandex.com", "yandex.ru",
    "zoho.com", "zohomail.com", "tutanota.com", "tuta.io", "fastmail.com", "hey.com", "qq.com", "163.com",
    "126.com", "mail.ru", "web.de", "inbox.com",
})
# Country versions such as hotmail.co.uk, yahoo.fr or outlook.sa.
_PUBLIC_FAMILIES = re.compile(r"^(hotmail|outlook|live|msn|yahoo|ymail|gmail|aol|gmx|yandex|windowslive)\.[a-z.]+$")


def clean_domain(value: str | None) -> str | None:
    """"Acme.com", "@acme.com " -> "acme.com"; None when empty or not a domain."""
    domain = (value or "").strip().lower().lstrip("@").rstrip(".")
    if not domain or len(domain) > 253 or not _DOMAIN.match(domain):
        return None
    return domain


def is_public_domain(domain: str) -> bool:
    return domain in _PUBLIC_DOMAINS or bool(_PUBLIC_FAMILIES.match(domain))


def email_domain(email: str | None) -> str | None:
    email = (email or "").strip().lower()
    return clean_domain(email.rsplit("@", 1)[1]) if "@" in email else None
