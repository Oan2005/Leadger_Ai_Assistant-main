"""
Password reset
==============

    POST /password/forgot  {email}                 -> always the same 200, whether or not the email has an account
    POST /password/reset   {token_hash, password}  -> sets the new password and signs out every session

The link is made with Supabase's admin API (`generate_link`, type "recovery") and emailed over the
same SMTP settings as invitations, rather than by Supabase's own mailer: that one is limited to a few
emails an hour and only redirects to URLs allow-listed in the Supabase dashboard. The link points to
the frontend's /reset-password page and carries Supabase's hashed recovery token, which
`verify_otp` accepts once and only until it expires (one hour by default, set in Supabase).
"""
import html
import logging
from email.message import EmailMessage
from email.utils import formataddr
from urllib.parse import urlencode

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field

from app import audit
from app.database.crud.users_crud import get_user_by_id
from app.features.invitation.routes import APP_BASE_URL, SMTP_FROM, deliver_email
from app.rate_limit import limit_auth, limit_password_reset
from app.supabase_client_package.supabase_connection import Supabase_admin, session_auth_client

logger = logging.getLogger(__name__)
password_router = APIRouter(tags=["auth"])

FORGOT_MESSAGE = "If an account exists for that email, we've sent it a link to reset the password."
INVALID_LINK = "This reset link is invalid or has expired. Request a new one."


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token_hash: str = Field(min_length=10, max_length=200)
    # Same rule as the frontend's passwordError (frontend/src/lib/validation.ts); bcrypt reads 72 bytes.
    password: str = Field(min_length=8, max_length=72)


def build_reset_url(token_hash: str) -> str:
    return f"{APP_BASE_URL}/reset-password?{urlencode({'token': token_hash})}"


def _reset_email(recipient: str, url: str) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = "Reset your Leadger password"
    msg["From"] = formataddr(("Leadger", SMTP_FROM))
    msg["To"] = recipient
    msg.set_content(
        "Someone asked to reset the password of your Leadger account.\n\n"
        f"Choose a new password here (the link expires in 1 hour):\n{url}\n\n"
        "If it wasn't you, ignore this email: your password stays the same.\n"
    )
    safe_url = html.escape(url)
    msg.add_alternative(
        f"""
        <h2>Reset your password</h2>
        <p>Someone asked to reset the password of your Leadger account.</p>
        <p>
          <a href="{safe_url}"
             style="display:inline-block;padding:10px 18px;background:#1f2a44;color:#ffffff;
                    text-decoration:none;border-radius:6px;font-weight:600">Choose a new password</a>
        </p>
        <p style="font-size:13px;color:#444">If the button doesn't work, copy this link into your browser:<br>
          <a href="{safe_url}" style="word-break:break-all">{safe_url}</a>
        </p>
        <p style="color:#666;font-size:13px">The link expires in 1 hour. If it wasn't you, ignore this email:
          your password stays the same.</p>
        """,
        subtype="html",
    )
    return msg


def send_reset_link(email: str) -> None:
    """Runs after the response is sent, so its timing reveals nothing about whether the account exists."""
    try:
        link = Supabase_admin.auth.admin.generate_link({"type": "recovery", "email": email})
        token_hash = link.properties.hashed_token
    except Exception as e:
        # Unknown emails land here too ("User not found"); nothing to send.
        logger.info("No password reset link for %s: %s", email, type(e).__name__)
        return
    deliver_email(_reset_email(email, build_reset_url(token_hash)), email, "Password reset")


@password_router.post("/password/forgot", dependencies=[Depends(limit_password_reset)])
def forgot_password(body: ForgotPasswordRequest, background: BackgroundTasks):
    background.add_task(send_reset_link, str(body.email).strip().lower())
    return {"success": True, "message": FORGOT_MESSAGE}


@password_router.post("/password/reset", dependencies=[Depends(limit_auth)])
def reset_password(body: ResetPasswordRequest):
    try:
        verified = session_auth_client().verify_otp({"token_hash": body.token_hash, "type": "recovery"})
    except Exception as e:
        logger.info("Password reset link rejected: %s", type(e).__name__)
        raise HTTPException(status_code=400, detail=INVALID_LINK)
    if not verified or not verified.user or not verified.session:
        raise HTTPException(status_code=400, detail=INVALID_LINK)

    try:
        Supabase_admin.auth.admin.update_user_by_id(verified.user.id, {"password": body.password})
    except Exception as e:
        message = str(e).lower()
        if "password" in message and ("weak" in message or "short" in message or "should" in message):
            raise HTTPException(status_code=400, detail="Choose a stronger password.")
        logger.exception("Could not set the new password of user %s", verified.user.id)
        raise HTTPException(status_code=500, detail="The password couldn't be changed. Please try again.")

    # Anyone who knew the old password is signed out too.
    try:
        Supabase_admin.auth.admin.sign_out(verified.session.access_token, "global")
    except Exception:
        logger.warning("Could not sign out the other sessions of user %s after a password reset", verified.user.id)

    try:
        profile = get_user_by_id(str(verified.user.id))
    except Exception:
        profile = None
    if profile:
        audit.record(profile, "auth.password_reset", target_type="member", target_id=profile["user_id"],
                     target_label=audit.member_label(profile))

    return {"success": True, "message": "Your password has been changed. Sign in with the new one."}
