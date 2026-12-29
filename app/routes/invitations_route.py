"""Admin invitation management: list the company's invitations and revoke pending ones.

The company always comes from the signed-in admin's own user record, never from the request,
and every query filters on it, so one company can't see or revoke another company's invitations.
"""
from app.auth.user_auth import caller_profile
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app import audit
from app.auth.user_auth import require_admin
from app.database.crud.invitation_crud import RevokeOutcome, list_company_invitations, revoke_invitation
from app.database.crud.users_crud import get_user_by_id
from app.models.pydantic_classes.invitation_pydantic import InvitationListResponse, RevokeInvitationResponse

logger = logging.getLogger(__name__)
invitations_route = APIRouter(tags=["invitations"])

_REVOKE_REFUSED = {
    RevokeOutcome.NOT_FOUND: (404, "Invitation not found."),
    RevokeOutcome.ALREADY_ACCEPTED: (409, "This invitation was already accepted. Remove the member from People instead."),
    RevokeOutcome.ALREADY_REVOKED: (409, "This invitation has already been revoked."),
    RevokeOutcome.EXPIRED: (409, "This invitation has already expired."),
}


def _admin(current_user) -> dict:
    admin = caller_profile(current_user, get_user_by_id)
    if admin is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return admin


def _admin_company_id(current_user) -> str:
    return str(_admin(current_user)["company_id"])


@invitations_route.get("/admin/invitations", response_model=InvitationListResponse)
def list_invitations(current_user=Depends(require_admin)):
    company_id = _admin_company_id(current_user)
    try:
        return {"invitations": list_company_invitations(company_id)}
    except Exception:
        logger.exception("Failed to list invitations for company %s", company_id)
        raise HTTPException(status_code=500, detail="Invitations couldn't be loaded. Please try again.")


@invitations_route.post("/admin/invitations/{invitation_id}/revoke", response_model=RevokeInvitationResponse)
def revoke(invitation_id: UUID, current_user=Depends(require_admin)):
    admin = _admin(current_user)
    company_id = str(admin["company_id"])
    try:
        outcome, invitation = revoke_invitation(str(invitation_id), company_id, revoked_by=str(current_user.id))
    except Exception:
        logger.exception("Failed to revoke invitation %s", invitation_id)
        raise HTTPException(status_code=500, detail="The invitation couldn't be revoked. Please try again.")

    if outcome is not RevokeOutcome.REVOKED:
        status_code, detail = _REVOKE_REFUSED[outcome]
        raise HTTPException(status_code=status_code, detail=detail)

    logger.info("Invitation %s revoked by %s", invitation_id, current_user.id)
    audit.record(admin, "member.invitation_revoked", target_type="invitation", target_id=invitation_id,
                 target_label=(invitation or {}).get("email"), details={"role": (invitation or {}).get("role")})
    return {"success": True, "invitation": invitation}
