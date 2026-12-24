import re
from uuid import UUID

from pydantic import BaseModel,EmailStr,field_validator

from .roles import UserRole

# Same rule as the frontend (frontend/src/lib/validation.ts NAMESPACE_PATTERN).
NAMESPACE_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])$")


def normalize_namespace(value: str) -> str:
    """Namespaces are stored and used in lowercase: Pinecone receives the lowercased name, so
    "Acme" and "acme" must be the same workspace ID everywhere, including the uniqueness check."""
    value = value.strip().lower()
    if not NAMESPACE_PATTERN.fullmatch(value):
        raise ValueError("Use 3-40 lowercase letters, numbers or hyphens. It can't start or end with a hyphen.")
    return value

class SignInRequest(BaseModel):
    email:EmailStr
    password :str

class SignInResponse(BaseModel):
    success: bool
    message: str
    user_id: str
    access_token: str
    refresh_token: str

class SignUpRequest(BaseModel):
    company_name:str
    full_name:str
    email:EmailStr
    password:str
    namespace:str
    phone:str

    @field_validator("namespace")
    @classmethod
    def _normalize_namespace(cls, value: str) -> str:
        return normalize_namespace(value)


class SignUpData(BaseModel):
    user_id: str
    email: EmailStr
    full_name: str
    company_id: str
    role: str
    namespace: str


class SignUpResponse(BaseModel):
    success: bool
    data: SignUpData

class InvitationToken(BaseModel):
    token: str

class SignUpInvitationRequest(BaseModel):
    email:EmailStr
    role:UserRole
    phone:str
    # Departments the person joins when they accept (Max plan).
    department_ids: list[UUID] = []

class SignUpInvitationData(BaseModel):
    email:EmailStr
    role:str

class SignUpInvitationResponse(BaseModel):
    success: bool
    data: SignUpInvitationData
    invite_url: str
    email_sent: bool
    email_error: str | None = None


class InvitedSignupRequest(BaseModel):
    token: str
    password: str
    full_name: str


class InvitedSignupResponse(BaseModel):
    full_name: str
    email: EmailStr
    message: str