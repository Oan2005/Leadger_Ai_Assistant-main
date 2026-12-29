from app.auth.user_auth import caller_profile
from app.rate_limit import limit_auth
from fastapi import APIRouter,Depends,HTTPException
from app.features.invitation.routes import create_invite_from_admin, validate_invitation, require_usable_invitation
from app.auth.user_auth import require_admin
from app.auth.sign_in_workflow import sign_in
from app.database.crud.company_crud import create_app, get_company_by_id, delete_company
from app.database.crud import departments_crud
from app.database.crud.users_crud import get_user_by_id, create_invited_user, users
from app.models.pydantic_classes.users_pydantic import RefreshTokenRequest
from app.supabase_client_package.supabase_connection import Supabase_client, Supabase_admin, session_auth_client
from app.auth.user_auth import get_current_user, security
from fastapi.security import HTTPAuthorizationCredentials
from psycopg2 import errors as pg_errors
from app.RAG.vector_database.pinecone_client import create_namespace
import hashlib
import logging
from app.database.crud.company_crud import Company
from app.models.pydantic_classes.auth_pydantic import *
from datetime import datetime, timezone
from app.database.crud.invitation_crud import check_invitation_accepted, mark_as_accepted
from app.auth.auth_exceptions import (
InvalidCredentialsError
)
from supabase_auth.errors import AuthApiError
from app.usage_limits import ensure_room_to_join
from app import audit
from app.auth import sso, sso_policy
from app.database.crud.users_crud import get_user_by_email

logger = logging.getLogger(__name__)
auth_router: APIRouter = APIRouter(tags=["auth"])

_NAMESPACE_CONSTRAINTS = {"companies_namespace_key", "companies_namespace_lower_key"}


def _rollback_signup(user_id, company_id, namespace_created: bool) -> None:
    """Undo a failed signup.

    The auth user goes first: deleting it cascades to the admin's `users` row, which otherwise
    blocks deleting the company (users.company_id has no ON DELETE CASCADE), leaving an orphan
    company that holds the namespace forever. The Pinecone namespace is deleted only if this
    signup created it; when it already existed it isn't ours and its vectors must not be wiped."""
    if user_id:
        try:
            Supabase_admin.auth.admin.delete_user(user_id)
        except Exception:
            logger.exception("Failed to rollback Auth user: %s", user_id)

    if company_id:
        try:
            result = delete_company(company_id, delete_vectors=namespace_created)
            if isinstance(result, dict) and not result.get("success"):
                logger.error("Failed to rollback company %s: %s", company_id, result.get("message"))
        except Exception:
            logger.exception("Failed to rollback company: %s", company_id)
@auth_router.post(
    "/signup/invited",
    response_model=InvitedSignupResponse,
    dependencies=[Depends(limit_auth)],
)
def sign_up_invited(data: InvitedSignupRequest):
    try:
        # 1-3. The invitation must exist and still be pending: not used, revoked or expired
        invitation = require_usable_invitation(data.token)
        hashed_token = invitation["token_hash"]
        # A workspace that requires Google or Microsoft sign-in (Max plan) takes no new passwords.
        if sso.invitation_options(str(invitation["company_id"]), invitation["role"])["required"]:
            raise HTTPException(status_code=403, detail={
                "code": "sso_required",
                "message": "Your workspace signs in with Google or Microsoft. Accept the invitation with one of them.",
            })
        # Before any account is created: the company may have shrunk its plan since the invitation.
        ensure_room_to_join(invitation["company_id"])

        # 4. Email comes ONLY from invitation
        email = invitation["email"]

        # 5. Create Supabase Auth account
        try:
            response = Supabase_admin.auth.admin.create_user({
                "email": email,
                "password": data.password,
                "email_confirm": True
            })
        except AuthApiError as e:
            if e.code == "email_exists" or "already" in e.message.lower():
                raise HTTPException(
                    status_code=409,
                    detail="An account with this email already exists. Sign in instead."
                )
            if e.code == "weak_password":
                raise HTTPException(status_code=400, detail=e.message)
            raise
        if not response.user.id:
            raise HTTPException(status_code=400, detail="failed to create auth table for user")


        user_id = response.user.id

        # 6. Create application user
        user_creation = create_invited_user(
            user_id=user_id,
            company_id=invitation["company_id"],
            full_name=data.full_name,
            email=email,
            role=invitation["role"],
            phone=invitation["phone"],
        )

        if not user_creation:
            Supabase_admin.auth.admin.delete_user(user_id)
            raise HTTPException(
                status_code=400,
                detail="Error during creating user record."
            )

        # Claims the invitation only if it is still pending, so a revoke that landed while the
        # account was being created wins. Deleting the auth user cascades to the users row.
        request_to_mark = mark_as_accepted(token_hash=hashed_token)
        if not request_to_mark:
            Supabase_admin.auth.admin.delete_user(user_id)
            raise HTTPException(
                status_code=400,
                detail="This invitation is no longer valid. Ask your workspace administrator for a new one."
            )

        # The departments the invitation named (department documents). If this fails the person
        # just starts with fewer documents, and an admin can add them on the People page.
        try:
            departments_crud.join_invitation_departments(hashed_token, user_id)
        except Exception:
            logger.exception("Could not add invited user %s to the invitation's departments", user_id)

        member = {"user_id": user_id, "company_id": str(invitation["company_id"]), "full_name": data.full_name,
                  "email": email, "role": invitation["role"]}
        audit.record(member, "member.joined", target_type="member", target_id=user_id,
                     target_label=audit.member_label(member),
                     details={"via": "invitation", "method": "password", "role": invitation["role"]})

        return {
            "full_name": data.full_name,
            "email": email,
            "message": "Account created successfully."
        }

    except HTTPException:
        raise

    except Exception as e:
        print(f"Invited signup error: {e}")
        #Supabase_admin.auth.admin.delete_user(user_id)
        raise HTTPException(
            status_code=500,
            detail="Unable to complete account registration."
        )
def _record_failed_sign_in(email: str) -> None:
    """A wrong password for a member goes in their company's log (unknown emails belong to no company)."""
    try:
        member = get_user_by_email(email)
    except Exception:
        logger.warning("Could not look up the account of a failed sign-in")
        return
    if member:
        audit.record(None, "auth.sign_in_failed", company_id=member["company_id"], target_type="member",
                     target_id=member["user_id"], target_label=audit.member_label(member),
                     details={"method": "password", "reason": "wrong_password"})


@auth_router.post(
    "/signin",
    response_model=SignInResponse,
    dependencies=[Depends(limit_auth)],
)
def login(data: SignInRequest):
    try:

        # 1. Authenticate with Supabase
        auth_response = sign_in(data=data)

        # 2. Get SkyJet application user
        user_info = get_user_by_id(
            auth_response["user_id"]
        )

        # Auth account exists, but application account doesn't
        if not user_info:
            print(
                f"Auth user exists but application user "
                f"does not exist: {auth_response['user_id']}"
            )

            raise HTTPException(
                status_code=403,
                detail="User Account Is Not Available."
            )

        # The company requires Google or Microsoft sign-in (Max plan; never for admins).
        if sso.password_blocked(user_info):
            try:
                Supabase_admin.auth.admin.sign_out(auth_response["access_token"], "local")
            except Exception:
                logger.warning("Could not end the refused password session of %s", user_info["user_id"])
            audit.record(None, "auth.sign_in_failed", company_id=user_info["company_id"], target_type="member",
                         target_id=user_info["user_id"], target_label=audit.member_label(user_info),
                         details={"method": "password", "reason": "sso_required"})
            raise HTTPException(status_code=403, detail={"code": "sso_required", "message": sso_policy.SSO_REQUIRED_MESSAGE})

        audit.record(user_info, "auth.signed_in", details={"method": "password"})

        # 3. Return clean response
        return {
            "success": True,
            "message": f"Welcome {user_info['full_name']}",
            "user_id": auth_response["user_id"],
            "access_token": auth_response["access_token"],
            "refresh_token": auth_response["refresh_token"]
        }

    except InvalidCredentialsError:
        _record_failed_sign_in(data.email)
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password."
        )

    except HTTPException:
        raise

    except Exception as e:
        print(f"Signin error: {e}")

        raise HTTPException(
            status_code=500,
            detail="Unable to complete sign in."
        )

@auth_router.post("/signup", response_model=SignUpResponse, dependencies=[Depends(limit_auth)])
def sign_up(data: SignUpRequest):

    user_id = None
    company_id = None
    namespace_created = False

    try:
        # =========================================================
        # 1. Create Supabase Auth user
        # =========================================================
        sign_up_request = session_auth_client().sign_up({
            "email": data.email,
            "password": data.password,
        })

        if not sign_up_request.user:
            raise HTTPException(
                status_code=400,
                detail="Unable to create authenticated account."
            )

        user_id = sign_up_request.user.id

        logger.info(
            "Supabase Auth user created: %s",
            user_id
        )

        # =========================================================
        # 2. Create company + first admin
        # =========================================================
        try:
            app_creation = create_app(
                company_data=Company(
                    company_name=data.company_name,
                    namespace=data.namespace
                ),
                full_name=data.full_name,
                email=data.email,
                phone=data.phone,
                user_supabase_id=user_id
            )
        except pg_errors.UniqueViolation as e:
            # The database is the authority on uniqueness (case-insensitive since migration 004),
            # which also settles two signups racing for the same namespace.
            if e.diag.constraint_name in _NAMESPACE_CONSTRAINTS:
                raise HTTPException(
                    status_code=409,
                    detail="Namespace already exists. Choose another one."
                )
            raise

        company_id = app_creation["company_id"]

        logger.info(
            "Company created: %s",
            company_id
        )

        # =========================================================
        # 3. Create Pinecone namespace
        # =========================================================
        company_namespace = create_namespace(data.namespace)

        if not company_namespace :
            raise HTTPException(
                status_code=409,
                detail="Namespace already exists. Choose another one."
            )

        namespace_created = True

        logger.info(
            "Pinecone namespace created: %s",
            data.namespace
        )

        # =========================================================
        # 4. Success
        # =========================================================
        return {
            "success": True,
            "data": {
                "user_id": user_id,
                "email": data.email,
                "full_name": data.full_name,
                "company_id": company_id,
                "role": "admin",
                "namespace": data.namespace
            }
        }

    except HTTPException:
        # ---------------------------------------------------------
        # Rollback expected errors
        # ---------------------------------------------------------

        _rollback_signup(user_id, company_id, namespace_created)

        raise

    except Exception:
        # ---------------------------------------------------------
        # Rollback unexpected errors
        # ---------------------------------------------------------

        logger.exception(
            "Unexpected signup failure. user_id=%s company_id=%s namespace=%s",
            user_id,
            company_id,
            data.namespace
        )

        _rollback_signup(user_id, company_id, namespace_created)

        raise HTTPException(
            status_code=500,
            detail="Unable to complete signup."
        )

@auth_router.post("/logout")
def sign_out(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    current_user=Depends(get_current_user)
):
    try:
        # Revoke the caller's own session, identified by the token they sent. The shared client's
        # sign_out() would act on whichever session it last stored, which is another user's.
        try:
            Supabase_client.auth.admin.sign_out(credentials.credentials, "global")
        except AuthApiError as e:
            # The session is already gone (expired or revoked elsewhere): logging out is done.
            logger.info("Logout for %s: session already ended (%s)", current_user.id, e.code)

        return {
            "success": True,
            "message": "Logged out successfully."
        }

    except Exception as e:

        print(f"Logout error: {e}")

        raise HTTPException(
            status_code=500,
            detail="Unable to log out."
        )


@auth_router.post("/refresh_token")
def refresh_token(data: RefreshTokenRequest):
    refresh_token = data.refresh_token
    try:
        response = session_auth_client().refresh_session(
            refresh_token=refresh_token
        )

        return {
            "success": True,
            "access_token": response.session.access_token,
            "refresh_token": response.session.refresh_token
        }

    except Exception as e:

        print(f"Refresh token error: {e}")

        raise HTTPException(
            status_code=401,
            detail="Invalid or expired refresh token."
        )

@auth_router.get("/test-current-user")
def test_current_user(
    current_user=Depends(require_admin)
):
    user_information = caller_profile(current_user, get_user_by_id)
    return {
        "current_user": user_information
    }



@auth_router.post("/admin/invite",response_model=SignUpInvitationResponse)
def create_invitation(
    data:SignUpInvitationRequest,
    current_user=Depends(require_admin)
):
    try:
        email = data.email
        role = data.role
        phone = data.phone


        requested_info = caller_profile(current_user, get_user_by_id)
        if requested_info is None:
            raise HTTPException(status_code=404,detail="User not found.")
        company_name = get_company_by_id(requested_info["company_id"])
        if company_name is None:
            raise HTTPException(status_code=404,detail="Company not found.")
        company_name = company_name["company_name"]

        check_email_invited = check_invitation_accepted(email=email, company_id=requested_info["company_id"])
        if check_email_invited == True:
            raise HTTPException(detail="Email exists and invitation was accepted",status_code=400)
        elif check_email_invited == False:
            raise HTTPException(detail="Email exists and invitation was not accepted",status_code=400)

        invite = create_invite_from_admin(
            email,role,phone,company_name=company_name,
            company_id=requested_info["company_id"],
            admin_id=requested_info["user_id"],
            department_ids=data.department_ids,
        )
        audit.record(requested_info, "member.invited", target_type="invitation", target_label=email,
                     details={"role": role, "departments": audit.department_names(requested_info["company_id"],
                                                                                  data.department_ids),
                              "email_sent": invite.get("email_sent")})

        return {
                "success":True,
                "data":{
                    "email":email,
                    "role":role,
                },
                **invite,
            }
    except HTTPException:
        raise

    except Exception as e:
        logger.exception(msg=e)
        raise HTTPException(
            status_code=500,
            detail=str(e)
        )


@auth_router.get("/company/invite/validate")
def validate_invite(token:str):
    result = validate_invitation(token)
    # Whether the invitation can (or must) be accepted with Google or Microsoft instead of a password.
    return {**result, "sso": sso.invitation_options(result["company_id"], result["role"])}