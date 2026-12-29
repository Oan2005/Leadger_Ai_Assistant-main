from app.auth.user_auth import caller_profile
from .route_services import HTTPException,APIRouter
from .route_services import get_current_user,Depends

from .route_services import change_role
from .route_services import delete_user_by_id
from ..auth.user_auth import require_admin
from ..database.crud.company_crud import get_company_by_id, is_company_owner
from ..database.crud.invitation_crud import check_invitation_accepted
from ..database.crud.users_crud import get_user_by_id, admin_update_employee, employee_update, check_user_exists, \
    get_users_by_company_id
from ..features.invitation.routes import create_invite_from_admin, validate_invitation
from ..models.pydantic_classes.users_pydantic import UpdateEmployeeByAdminRequest, \
    UpdateEmployeeByAdminResponse, SendInvitationToEmployee, UpdateEmployeeByEmployeeRequest
from ..models.pydantic_classes.roles import UserRole
from .. import audit
from ..database.crud import sso_crud
import logging
users_route = APIRouter(tags=['users'])
logger = logging.getLogger(__name__)

_OWNER_PROTECTED = "This person registered the company, so they can't be removed and stay an administrator."


def _record_member_changes(actor: dict, before: dict | None, after: dict) -> None:
    """Audit entries for a change to someone's details: their role separately, the rest together.
    ``after`` holds the requested values (None: unchanged)."""
    if not before or str(before.get("company_id")) != str(actor.get("company_id")):
        return
    changes = {field: [before.get(field), value] for field, value in after.items()
               if value is not None and value != before.get(field)}
    role = changes.pop("role", None)
    target = {"target_type": "member", "target_id": before["user_id"], "target_label": audit.member_label(before)}
    if role:
        audit.record(actor, "member.role_changed", **target, details={"from": role[0], "to": role[1]})
    if changes:
        audit.record(actor, "member.updated", **target, details={"changes": changes})


def _protect_owner(user_id: str, company_id: str):
    if is_company_owner(user_id, company_id):
        raise HTTPException(status_code=403, detail=_OWNER_PROTECTED)

#test endpoint
@users_route.post('/company/users/me')
def active_user(current_user=Depends(get_current_user)):
    try:
        profile = caller_profile(current_user, get_user_by_id)
        if profile is None:
            return None
        # Only an admin can be the owner, so nobody else pays for the lookup.
        is_owner = profile["role"] == "admin" and is_company_owner(profile["user_id"], profile["company_id"])
        return {**profile, "is_owner": is_owner}

    except HTTPException:
        raise

    except Exception:
        logger.exception("Failed to retrieve active user")
        raise HTTPException(
            status_code=500,
            detail="Internal server error"
        )
#Later
@users_route.delete('/company/users/{user_id}')
def delete_user(
    user_id: str,
    current_user=Depends(require_admin)
):
    try:
        # The company always comes from the signed-in admin's own record, never from the request.
        requester = caller_profile(current_user, get_user_by_id)
        if requester is None:
            raise HTTPException(status_code=404, detail="User not found")

        if str(user_id) == str(requester["user_id"]):
            raise HTTPException(status_code=400, detail="You can't remove your own account.")

        # A user in another company gets the same 404 as one that doesn't exist.
        target = get_user_by_id(user_id)
        if target is None or str(target["company_id"]) != str(requester["company_id"]):
            raise HTTPException(
                status_code=404,
                detail="User not found"
            )

        _protect_owner(user_id, requester["company_id"])

        result = delete_user_by_id(user_id=user_id, company_id=requester["company_id"])
        if result.get("success"):
            audit.record(requester, "member.removed", target_type="member", target_id=user_id,
                         target_label=audit.member_label(target), details={"role": target["role"]})
            # They can't come straight back through the company's email domain (Google/Microsoft sign-in).
            try:
                sso_crud.block_rejoining(requester["company_id"], target["email"])
            except Exception:
                logger.exception("Could not stop removed member %s rejoining by email domain", user_id)
        return result


    except HTTPException:
        raise

    except Exception:
        logger.exception("Error while deleting user")

        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred"
        )

#Works Good
@users_route.patch('/company/users/{user_id}/{role}')
def update_role(user_id:str,role:UserRole,current_user = Depends(require_admin)):
    try:
        # returns True OR False
        check_user_valid = check_user_exists(user_id)
        if(
            not check_user_valid
        ):
            raise HTTPException(status_code=404,detail='User not found')
        requested_info = caller_profile(current_user, get_user_by_id)
        requested_company = requested_info["company_id"]
        if role != "admin":
            _protect_owner(user_id, requested_company)
        before = audit.lookup(get_user_by_id, user_id)
        response = change_role(user_id, company_id=requested_company, role=role)
        if response is False:
            raise HTTPException(status_code=403,detail='Failed to Update the User Role')
        _record_member_changes(requested_info, before, {"role": str(role)})
        return {"message":"User Role Updated Successfully"}
    except HTTPException:
        raise
#Done
@users_route.post("/company/users/invite_user")
def invite_user(
    data:SendInvitationToEmployee,
    current_user=Depends(require_admin)
):
    try:
        email = data.email

        # Get current user's information
        requested_information = caller_profile(current_user, get_user_by_id)

        if not requested_information or requested_information is None:
            raise HTTPException(
                status_code=404,
                detail="User information not found."
            )

        company_id = requested_information["company_id"]

        # Refuse when this company's newest invitation for the email was already accepted
        if check_invitation_accepted(email, company_id=company_id):
            raise HTTPException(
                status_code=409,
                detail="An active invitation already exists for this email nor Didnt accpeted."
            )

        # Get company information
        requested_company = get_company_by_id(company_id)

        if not requested_company or requested_company.get("success") is not True:
            raise HTTPException(
                status_code=404,
                detail="Company not found."
            )

        company_name = requested_company["company_name"]

        # Create invitation
        invite = create_invite_from_admin(
            email,
            data.role,
            data.phone,
            company_name=company_name,
            company_id=company_id,
            admin_id=requested_information["user_id"],
            department_ids=data.department_ids,
        )
        audit.record(requested_information, "member.invited", target_type="invitation", target_label=email,
                     details={"role": data.role, "resent": True,
                              "departments": audit.department_names(company_id, data.department_ids),
                              "email_sent": invite.get("email_sent")})

        return {"success": True, "data": {"email": email, "role": data.role}, **invite}

    except HTTPException:
        raise

    except Exception as e:
        print(f"Invitation error: {e}")

        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while creating the invitation."
        )



#Works Good
@users_route.patch("/admin/employee/{employee_id}")
def update_employee_by_admin(
    employee_id: str,
    data: UpdateEmployeeByAdminRequest,
    current_user=Depends(require_admin)
):

    check_user = check_user_exists(employee_id)
    if not check_user:
        raise HTTPException(status_code=404,detail='Employee not found')
    requested_info = caller_profile(current_user, get_user_by_id)
    company_id = requested_info["company_id"]

    if data.role is not None and data.role != "admin":
        _protect_owner(employee_id, company_id)

    before = audit.lookup(get_user_by_id, employee_id)
    request = admin_update_employee(
        company_id=company_id,
        user_id=employee_id,
        full_name=data.full_name,
        phone=data.phone,
        role=data.role,
    )

    if not request["success"]:
        raise HTTPException(status_code=404, detail=request["error"])

    _record_member_changes(requested_info, before,
                           {"full_name": data.full_name, "phone": data.phone, "role": data.role})

    return {
        "full_name":data.full_name,
        "phone":data.phone,
        "role":data.role,
    }
#Works Good
@users_route.patch("/employee/{employee_id}")
def update_employee_by_employee(
    data:UpdateEmployeeByEmployeeRequest,
    current_user=Depends(get_current_user)
):
    try:
        requested_info = caller_profile(current_user, get_user_by_id)

        if not requested_info or requested_info is None:
            raise HTTPException(
                status_code=404,
                detail="Employee not found."
            )

        user_id = requested_info["user_id"]
        company_id = requested_info["company_id"]
        user_name = requested_info["full_name"]

        request = employee_update(
            full_name=data.full_name,
            phone=data.phone,
            company_id=company_id,
            user_id=user_id
        )

        if request.get("success") is True:
            _record_member_changes(requested_info, requested_info,
                                   {"full_name": data.full_name, "phone": data.phone})
            return {
                "success": True,
                "message": f"{user_name} updated successfully."
            }

        raise HTTPException(
            status_code=404,
            detail=request.get("error", "Employee could not be updated.")
        )

    except HTTPException:
        raise

    except Exception as e:
        print(f"Employee update error: {e}")

        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while updating the employee."
        )





