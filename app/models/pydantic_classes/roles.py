"""The one definition of a user role, matching the database CHECK constraints on
`users.role` and `invitations.role` (both: 'admin', 'hr', 'employee').

Requests may send any casing ("HR", "Admin", " employee "); it is normalised to the lowercase
value the database stores, and anything else is rejected with a 422 before it reaches SQL."""
from typing import Annotated, Literal

from pydantic import BeforeValidator

ROLES = ("admin", "hr", "employee")


def normalize_role(value):
    if isinstance(value, str):
        return value.strip().lower()
    return value


UserRole = Annotated[Literal["admin", "hr", "employee"], BeforeValidator(normalize_role)]
