"""
Departments and department documents (Max plan): admins create departments, put people in them,
and limit documents to some of them. app/RAG/document_access.py applies the restrictions in chat.

Restrictions are enforced on every plan, so a downgrade never opens a document to everyone. On a
plan without the feature, the only change allowed is making a document visible to everyone again.
"""
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import audit
from app.auth.user_auth import caller_profile, require_admin
from app.database.crud import departments_crud as crud
from app.database.crud.documents_crud import get_filename
from app.database.crud.users_crud import get_user_by_id
from app.plans import DEPARTMENT_DOCUMENTS
from app.usage_limits import ensure_feature

logger = logging.getLogger(__name__)
departments_route = APIRouter(tags=["departments"])

_UNAVAILABLE = "Departments are unavailable right now. Please try again."
_NOT_FOUND = "Department not found."
_UNKNOWN = "One of the departments no longer exists. Refresh and try again."


class DepartmentIn(BaseModel):
    name: str = Field(max_length=200)


class DepartmentIds(BaseModel):
    department_ids: list[UUID] = Field(default_factory=list, max_length=crud.MAX_DEPARTMENTS)


class DocumentAccessIn(BaseModel):
    """``restricted`` False: everyone in the company. True: only ``department_ids`` (none: only
    admins and HR)."""
    restricted: bool
    department_ids: list[UUID] = Field(default_factory=list, max_length=crud.MAX_DEPARTMENTS)


def _profile(current_user) -> dict:
    profile = caller_profile(current_user, get_user_by_id)
    if not profile:
        raise HTTPException(status_code=404, detail="User not found.")
    return profile


def _caller(current_user) -> tuple[str, str]:
    profile = _profile(current_user)
    return str(profile["company_id"]), str(profile["user_id"])


def _clean_name(name: str) -> str:
    name = crud.clean_name(name)
    if not name:
        raise HTTPException(status_code=422, detail="Name the department.")
    if len(name) > crud.MAX_NAME_CHARS:
        raise HTTPException(status_code=422, detail="Keep the department name under 60 characters.")
    return name


_DUPLICATE = HTTPException(status_code=409, detail={
    "code": "duplicate_department", "message": "There is already a department with this name.",
})


def check_departments(company_id: str, department_ids) -> list[str]:
    """The ids as strings, after making sure every one is a department of the company."""
    ids = sorted({str(d) for d in department_ids})
    try:
        unknown = crud.unknown_departments(company_id, ids)
    except Exception:
        logger.exception("Could not check departments for company %s", company_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    if unknown:
        raise HTTPException(status_code=422, detail=_UNKNOWN)
    return ids


@departments_route.get("/departments")
def list_departments(current_user=Depends(require_admin)):
    """The company's departments, with how many people and documents each has. Readable on every
    plan, so a company that left Max still sees the restrictions it has."""
    company_id, _ = _caller(current_user)
    try:
        return {"departments": crud.list_departments(company_id)}
    except Exception:
        logger.exception("Could not list departments for company %s", company_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)


@departments_route.post("/departments", status_code=201)
def create_department(body: DepartmentIn, current_user=Depends(require_admin)):
    profile = _profile(current_user)
    company_id, user_id = str(profile["company_id"]), str(profile["user_id"])
    ensure_feature(company_id, DEPARTMENT_DOCUMENTS)
    name = _clean_name(body.name)
    try:
        department = crud.create_department(company_id, name, user_id)
    except crud.DuplicateDepartment:
        raise _DUPLICATE
    except crud.TooManyDepartments:
        raise HTTPException(status_code=422, detail="A workspace can have up to 100 departments.")
    except Exception:
        logger.exception("Could not create a department for company %s", company_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    audit.record(profile, "department.created", target_type="department", target_id=department["department_id"],
                 target_label=department["name"])
    return {"department": department}


@departments_route.put("/departments/{department_id}")
def rename_department(department_id: UUID, body: DepartmentIn, current_user=Depends(require_admin)):
    profile = _profile(current_user)
    company_id = str(profile["company_id"])
    ensure_feature(company_id, DEPARTMENT_DOCUMENTS)
    name = _clean_name(body.name)
    try:
        old_name = audit.department_names(company_id, [department_id])
        department = crud.rename_department(company_id, str(department_id), name)
    except crud.DuplicateDepartment:
        raise _DUPLICATE
    except Exception:
        logger.exception("Could not rename department %s", department_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    if department is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    if old_name and old_name[0] != department["name"]:
        audit.record(profile, "department.renamed", target_type="department", target_id=department["department_id"],
                     target_label=department["name"], details={"from": old_name[0]})
    return {"department": department}


@departments_route.delete("/departments/{department_id}")
def delete_department(department_id: UUID, current_user=Depends(require_admin)):
    """Its members leave it. Documents restricted to it stay restricted: those it was the last
    department of become visible to admins and HR only (counted in the result)."""
    profile = _profile(current_user)
    company_id = str(profile["company_id"])
    ensure_feature(company_id, DEPARTMENT_DOCUMENTS)
    try:
        name = audit.department_names(company_id, [department_id])
        result = crud.delete_department(company_id, str(department_id))
    except Exception:
        logger.exception("Could not delete department %s", department_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    if result is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    audit.record(profile, "department.deleted", target_type="department", target_id=department_id,
                 target_label=name[0] if name else None,
                 details={"documents_admin_only": result.get("documents_admin_only")})
    return result


@departments_route.put("/company/users/{user_id}/departments")
def set_member_departments(user_id: UUID, body: DepartmentIds, current_user=Depends(require_admin)):
    """Replaces the person's departments. Takes effect on their next question."""
    profile = _profile(current_user)
    company_id = str(profile["company_id"])
    ensure_feature(company_id, DEPARTMENT_DOCUMENTS)
    ids = check_departments(company_id, body.department_ids)
    # Only the audit entry needs what they had before.
    known = audit.lookup(crud.member_departments, company_id)
    before = known.get(str(user_id), []) if known is not None else None
    try:
        department_ids = crud.set_member_departments(company_id, str(user_id), ids)
    except Exception:
        logger.exception("Could not set the departments of user %s", user_id)
        raise HTTPException(status_code=500, detail=_UNAVAILABLE)
    if department_ids is None:
        raise HTTPException(status_code=404, detail="Member not found.")
    if before is None or sorted(before) != sorted(department_ids):
        member = audit.lookup(get_user_by_id, str(user_id))
        audit.record(profile, "member.departments_changed", target_type="member", target_id=user_id,
                     target_label=audit.member_label(member),
                     details={"departments": audit.department_names(company_id, department_ids),
                              "was": audit.department_names(company_id, before) if before is not None else None})
    return {"user_id": str(user_id), "department_ids": department_ids}


@departments_route.put("/documents/{document_id}/access")
def set_document_access(document_id: UUID, body: DocumentAccessIn, current_user=Depends(require_admin)):
    """Who can get answers from a document. Takes effect on the next question. Restricting needs the
    Max plan; making a document visible to everyone again works on any plan."""
    profile = _profile(current_user)
    company_id = str(profile["company_id"])
    ids: list[str] = []
    if body.restricted:
        ensure_feature(company_id, DEPARTMENT_DOCUMENTS)
        ids = check_departments(company_id, body.department_ids)
    try:
        result = crud.set_document_access(company_id, str(document_id), body.restricted, ids)
    except Exception:
        logger.exception("Could not change the access of document %s", document_id)
        raise HTTPException(status_code=500, detail="The document’s access couldn’t be changed. Please try again.")
    if result is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    audit.record(profile, "document.access_changed", target_type="document", target_id=document_id,
                 target_label=_filename(company_id, document_id),
                 details={"restricted": body.restricted, "departments": audit.department_names(company_id, ids)})
    return result


def _filename(company_id: str, document_id) -> str | None:
    try:
        return get_filename(company_id, str(document_id))
    except Exception:
        logger.warning("Could not read the file name of document %s for the audit log", document_id)
        return None
