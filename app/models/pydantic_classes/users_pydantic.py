from .model_service import BaseModel,EmailStr,field_validator
from uuid import UUID

from .roles import UserRole

class UpdateEmployeeByAdminRequest(BaseModel):
    full_name: str | None = None
    phone:str | None = None
    role:UserRole | None = None

class UpdateEmployeeByAdminResponse(BaseModel):
    full_name: str | None = None
    phone:str | None = None
    role:str | None = None

class SendInvitationToEmployee(BaseModel):
    email: EmailStr
    role: UserRole
    phone: str
    # Departments the person joins when they accept (Max plan).
    department_ids: list[UUID] = []

class UpdateEmployeeByEmployeeRequest(BaseModel):
    full_name: str | None = None
    phone:str | None = None

class RefreshTokenRequest(BaseModel):
    refresh_token: str

    @field_validator('refresh_token')
    def validate_refresh_token(cls, v):
        if len(v) <12:
            raise ValueError('Refresh token is too short')
        return v





