from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

InvitationStatus = Literal["pending", "accepted", "expired", "revoked"]


class InvitationRecord(BaseModel):
    """What an admin sees about an invitation. Deliberately has no token hash or company id."""
    id: UUID
    email: str
    phone: str | None = None
    role: str
    status: InvitationStatus
    created_at: datetime
    expires_at: datetime
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None
    invited_by: str | None = None
    revoked_by: str | None = None
    # Departments the person joins on accepting (Max plan); deleted ones are left out.
    department_ids: list[str] = []


class InvitationListResponse(BaseModel):
    invitations: list[InvitationRecord]


class RevokeInvitationResponse(BaseModel):
    success: bool
    invitation: InvitationRecord
