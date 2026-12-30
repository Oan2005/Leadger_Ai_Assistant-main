import logging

from app.auth.user_auth import caller_profile
from .route_services import HTTPException,APIRouter
from .route_services import Depends
from .route_services import delete_company,get_users_by_company_id
from ..auth.user_auth import require_admin
from ..database.crud.company_crud import get_company_owner_id, get_namespace_by_company_id, is_company_owner, \
    update_company_name, check_company_existence
from ..database.crud import departments_crud
from ..database.crud.users_crud import get_user_by_id
from ..supabase_client_package.supabase_connection import Supabase_admin
from .. import audit
from ..chat_apps import slack
from ..database.crud import slack_crud
from ..database.crud.company_crud import get_company_by_id

logger = logging.getLogger(__name__)

company_route = APIRouter(tags=['company'])


@company_route.delete("/delete_company")
def delete_all_company(current_user = Depends(require_admin)):
    user_information = caller_profile(current_user, get_user_by_id)
    if not user_information:
        raise HTTPException(status_code=404, detail="User not found")
    if not is_company_owner(user_information["user_id"], user_information["company_id"]):
        raise HTTPException(status_code=403, detail="Only the person who registered this company can delete the workspace.")
    user_name = user_information["full_name"]

    # Read first: deleting the company deletes it.
    slack_connection = audit.lookup(slack_crud.for_company, user_information["company_id"])
    result = delete_company(user_information["company_id"])
    if not result.get("success"):
        status = 404 if result.get("message") == "Company not found." else 500
        raise HTTPException(status_code=status, detail=result.get("message") or "The workspace could not be deleted.")

    if slack_connection and slack.configured():
        slack.uninstall(slack_connection)

    # Sign-ins last, once their `users` rows are gone (see delete_company). The workspace is already
    # deleted, so a failure here is logged, not reported: a leftover sign-in belongs to no workspace
    # and the app tells that person so.
    for user_id in result.get("user_ids", []):
        try:
            Supabase_admin.auth.admin.delete_user(user_id)
        except Exception:
            logger.exception("Workspace deleted, but its member's sign-in %s could not be deleted", user_id)

    return {"message": "{} deleted all company records".format(user_name)}

@company_route.get("/company/users")
def get_company_users(current_user = Depends(require_admin)):
    requested_person = caller_profile(current_user, get_user_by_id)

    if requested_person is None:
        raise HTTPException(status_code=404, detail="User not found")
    user_company_id = requested_person["company_id"]

    users = get_users_by_company_id(user_company_id)
    if users is False:
        raise HTTPException(status_code=404, detail="No users exists in the Company")
    # Each member's department ids (department documents), keyed by user id.
    try:
        departments = departments_crud.member_departments(user_company_id)
    except Exception:
        logger.exception("Could not read member departments for company %s", user_company_id)
        departments = None
    return {**users, "owner_id": get_company_owner_id(user_company_id), "departments": departments}


#DONE
@company_route.get("/company/company_id")
def get_namespace(current_user = Depends(require_admin)):
    try:
        requested_person = caller_profile(current_user, get_user_by_id)
        if requested_person is None:
            raise HTTPException(status_code=404, detail="User not found")

        user_company_id = requested_person["company_id"]
        if check_company_existence(user_company_id) is False:
            raise HTTPException(status_code=404, detail="Company does not exist")

        company_namespace = get_namespace_by_company_id(user_company_id)
        if company_namespace is False:
            raise HTTPException(status_code=404, detail="Company namespace doesnt exists")
        return company_namespace["namespace"]
    except Exception as e:
        return e

#DONE
@company_route.patch("/company/company_id/{new_name}")
def change_company_name(new_name:str,current_user = Depends(require_admin)):
    requested_person = caller_profile(current_user, get_user_by_id)
    if requested_person is None:
        raise HTTPException(status_code=404, detail="User not found")
    if check_company_existence(requested_person["company_id"]) is False:
        raise HTTPException(status_code=404, detail="Company does not exist")
    requested_company = requested_person["company_id"]
    before = audit.lookup(get_company_by_id, requested_company)
    update_request = update_company_name(requested_company,new_name)
    if update_request is False:
        raise HTTPException(status_code=409, detail="Company name already exists")
    if isinstance(update_request, dict) and update_request.get("success"):
        old_name = before.get("company_name") if isinstance(before, dict) else None
        if old_name != update_request["company_name"]:
            audit.record(requested_person, "company.renamed", target_type="company", target_id=requested_company,
                         target_label=update_request["company_name"],
                         details={"from": old_name, "to": update_request["company_name"]})
    return update_request


