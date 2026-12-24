import html
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from urllib.parse import urlencode

from .services import (load_dotenv,os,datetime,
                       timezone,timedelta,secrets,hashlib,Supabase_admin,HTTPException)
from ...database.crud.invitation_crud import create_invitation, get_invitation
from ...database.crud.users_crud import email_has_account
from ...database.crud import departments_crud
from ...plans import DEPARTMENT_DOCUMENTS
from ...usage_limits import ensure_feature, ensure_member_capacity

load_dotenv()

logger = logging.getLogger(__name__)

# Any SMTP mailbox works, e.g. Gmail with an app password (free, ~500 recipients/day).
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD")
SMTP_FROM = os.getenv("SMTP_FROM") or SMTP_USER
# Where replies go, e.g. support@yourdomain. Unset: replies go to SMTP_FROM.
SUPPORT_EMAIL = (os.getenv("SUPPORT_EMAIL") or "").strip() or None
APP_BASE_URL = os.getenv("APP_BASE_URL", "https://numeric-oven-suitcase.ngrok-free.dev").rstrip("/")

# Shown to the admin; deliberately free of hosts, usernames and provider responses.
_EMAIL_NOT_CONFIGURED = "Email sending isn't set up on the server yet."
_EMAIL_AUTH_FAILED = "The email server rejected the sign-in details configured on the server."
_EMAIL_REFUSED = "The email provider refused to deliver to this address."
_EMAIL_UNREACHABLE = "The email server couldn't be reached."
_EMAIL_FAILED = "The email couldn't be sent."


def _smtp_config_problem() -> str | None:
    """Spot settings that can never authenticate, so the log names the fix instead of a bare 535."""
    if not (SMTP_USER and SMTP_PASSWORD):
        return "SMTP_USER and SMTP_PASSWORD are not set"
    host = SMTP_HOST.lower()
    if "resend" in host and SMTP_USER != "resend":
        return ("Resend's SMTP username must be the literal word 'resend' (the API key is the password); "
                "Resend also only delivers to the account owner until a sending domain is verified")
    if "gmail" in host and len(SMTP_PASSWORD.replace(" ", "")) != 16:
        return ("Gmail needs a 16-character app password from https://myaccount.google.com/apppasswords "
                "(2-Step Verification required), not the account password or another provider's key")
    return None


_config_problem = _smtp_config_problem()
if _config_problem:
    logger.warning("Invitation email is misconfigured: %s", _config_problem)


def build_invite_url(invitation_token: str) -> str:
    return f"{APP_BASE_URL}/company/invite/validate?{urlencode({'token': invitation_token})}"


def send_invitation_email(
    recipient_email,
    company_name,
    role,
    invite_url
) -> str | None:
    """Send the invitation over SMTP. Returns None once the server accepts it, otherwise an
    admin-safe reason, so the admin can still share the link by hand."""
    if not (SMTP_USER and SMTP_PASSWORD):
        logger.warning("SMTP_USER/SMTP_PASSWORD are not set; invitation email to %s not sent", recipient_email)
        return _EMAIL_NOT_CONFIGURED

    msg = EmailMessage()
    msg["Subject"] = f"Invitation to {company_name}"
    msg["From"] = formataddr(("Leadger", SMTP_FROM))
    msg["To"] = recipient_email
    msg.set_content(
        f"You have been invited to join {company_name} as {role}.\n\n"
        f"Create your account here (the link expires in 24 hours):\n{invite_url}\n"
    )
    # The URL is also printed as text: some mail clients (Gmail among them) drop the href of links
    # they won't rewrite, such as http://localhost during development, which left no link at all.
    safe_url = html.escape(invite_url)
    msg.add_alternative(
        f"""
        <h2>You're invited!</h2>
        <p>You have been invited to join <strong>{html.escape(company_name)}</strong>.</p>
        <p>Role: <strong>{html.escape(role)}</strong></p>
        <p>
          <a href="{safe_url}"
             style="display:inline-block;padding:10px 18px;background:#1f2a44;color:#ffffff;
                    text-decoration:none;border-radius:6px;font-weight:600">Accept invitation</a>
        </p>
        <p style="font-size:13px;color:#444">If the button doesn't work, copy this link into your browser:<br>
          <a href="{safe_url}" style="word-break:break-all">{safe_url}</a>
        </p>
        <p style="color:#666;font-size:13px">This link expires in 24 hours.</p>
        """,
        subtype="html",
    )

    return deliver_email(msg, recipient_email, "Invitation")


# Many networks and hosts block one of the two standard submission ports. When the configured one
# can't be reached the other is tried, and the one that worked is used first from then on.
_FALLBACK_PORT = {587: 465, 465: 587}
_CONNECT_TIMEOUT = 10
_SEND_TIMEOUT = 15
_working_port = SMTP_PORT


def _open_connection(port: int) -> smtplib.SMTP:
    """A connected, encrypted SMTP session on ``port``, before signing in."""
    context = ssl.create_default_context()
    if port == 465:
        smtp = smtplib.SMTP_SSL(SMTP_HOST, port, timeout=_CONNECT_TIMEOUT, context=context)
    else:
        smtp = smtplib.SMTP(SMTP_HOST, port, timeout=_CONNECT_TIMEOUT)
        try:
            smtp.starttls(context=context)
        except Exception:
            smtp.close()
            raise
    smtp.sock.settimeout(_SEND_TIMEOUT)
    return smtp


def _connect() -> smtplib.SMTP:
    """Only connecting is retried on the other port, never sending, so nobody gets an email twice."""
    global _working_port
    port = _working_port
    try:
        return _open_connection(port)
    except (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected, OSError) as e:
        other = _FALLBACK_PORT.get(port)
        # A bad certificate is not a blocked port; don't work around it.
        if other is None or isinstance(e, ssl.SSLCertVerificationError):
            raise
        logger.warning("%s:%s can't be reached (%s); trying port %s", SMTP_HOST, port, e, other)
        smtp = _open_connection(other)
        _working_port = other
        return smtp


def deliver_email(msg: EmailMessage, recipient_email: str, purpose: str) -> str | None:
    """Sends a prepared message over SMTP. Returns None once the server accepts it, otherwise a
    user-safe reason; the details go to the log."""
    if not (SMTP_USER and SMTP_PASSWORD):
        logger.warning("SMTP_USER/SMTP_PASSWORD are not set; %s email to %s not sent", purpose, recipient_email)
        return _EMAIL_NOT_CONFIGURED

    if SUPPORT_EMAIL and "Reply-To" not in msg:
        msg["Reply-To"] = SUPPORT_EMAIL

    try:
        with _connect() as smtp:
            smtp.login(SMTP_USER, SMTP_PASSWORD)
            refused = smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        reason = _EMAIL_AUTH_FAILED
        detail = f"login rejected ({e.smtp_code})"
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError) as e:
        reason = _EMAIL_REFUSED
        detail = f"message refused: {e}"
    except (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected, OSError) as e:
        reason = _EMAIL_UNREACHABLE
        detail = f"connection failed: {type(e).__name__}: {e}"
    except smtplib.SMTPException as e:
        reason = _EMAIL_FAILED
        detail = f"{type(e).__name__}: {e}"
    else:
        if not refused:
            return None
        reason = _EMAIL_REFUSED
        detail = f"recipient refused: {refused}"

    hint = _config_problem
    if not hint and "testing emails" in detail:
        hint = "Resend only delivers to the account owner until a sending domain is verified"
    logger.error(
        "%s email to %s via %s:%s failed, %s%s", purpose,
        recipient_email, SMTP_HOST, _working_port, detail, f". Likely cause: {hint}" if hint else "",
    )
    return reason


def _invitation_departments(company_id: str, department_ids) -> list[str]:
    """Departments for an invitation: the Max plan and the company's own departments only."""
    ids = sorted({str(d) for d in department_ids or []})
    if not ids:
        return []
    ensure_feature(company_id, DEPARTMENT_DOCUMENTS)
    if departments_crud.unknown_departments(company_id, ids):
        raise HTTPException(status_code=422, detail="One of the departments no longer exists. Refresh and try again.")
    return ids


def create_invite_from_admin(email:str,role:str,phone:str,company_name:str,company_id:str,admin_id:str,
                             department_ids=None):
    try:
        department_ids = _invitation_departments(company_id, department_ids)
        if email_has_account(email):
            raise HTTPException(status_code=409, detail="An account with this email already exists.")
        # Pending invitations hold a seat in the plan's member limit (app/plans.py).
        ensure_member_capacity(company_id, invite_email=email)

        token = secrets.token_urlsafe(32)
        expires_at = datetime.now(timezone.utc) + timedelta(hours=24)

        hashed_token = hashlib.sha256(
            token.encode()
        ).hexdigest()

        # Store invitation
        # result =  Supabase_admin.table("invitations").insert({
        #     "email": email,
        #     "company_id": "ca1550f0-c096-46eb-a174-88a7e6c8ae61",
        #     "role": role,
        #     "token_hash": hashed_token,
        #     "created_by": "3800bca6-3868-42e2-a024-2e2dfb9186b7",
        #     "phone":phone,
        #     "expires_at": expires_at.isoformat(),
        # }).execute()
        result = create_invitation(
            email = email,
            company_id=company_id,
            role=role,
            token_hash=hashed_token,
            admin_id=admin_id,
            phone=phone,
            department_ids=department_ids,
        )
        if result is None:
            raise HTTPException(detail="error during creating invitation", status_code=500)

        invite_url = build_invite_url(token)
        email_error = send_invitation_email(
            email,
            company_name=company_name,
            role=role,
            invite_url=invite_url
        )

        return {"invite_url": invite_url, "email_sent": email_error is None, "email_error": email_error}

    except HTTPException:
        raise

    except Exception:
        logger.exception("Failed to create invitation for %s", email)
        raise HTTPException(
            status_code=500,
            detail="The invitation could not be created. Please try again."
        )


_UNUSABLE_INVITATION = {
    "accepted": "This invitation has already been used.",
    "revoked": "This invitation has been revoked.",
    "expired": "This invitation has expired.",
}


def require_usable_invitation(token: str) -> dict:
    """Resolve an invitation link token, or raise 400 when the link can't be used to register.

    Both the link check and the invited signup go through here, so a revoked, expired or used
    link is rejected the same way everywhere."""
    hashed_token = hashlib.sha256(token.encode()).hexdigest()
    invitation = get_invitation(token_hash=hashed_token)

    if invitation is None:
        raise HTTPException(status_code=400, detail="This invitation link is invalid.")

    reason = _UNUSABLE_INVITATION.get(invitation["status"])
    if reason:
        raise HTTPException(status_code=400, detail=reason)

    return invitation


def validate_invitation(token: str):
    invitation = require_usable_invitation(token)
    return {
        "valid": True,
        "email": invitation["email"],
        "role": invitation["role"],
        "company_id": str(invitation["company_id"]),
    }


