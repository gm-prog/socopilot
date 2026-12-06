"""Authentication schemas."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

# The only role public self-service registration may ever produce.
#
# /auth/register is unauthenticated and creates a brand-new tenant together
# with its first user, so any role above the least-privileged one is a
# self-service privilege escalation: a caller could mint an `admin` or `lead`
# account for a tenant it just invented. Privileged accounts are provisioned
# out of band instead (backend/scripts/seed_admin.py, or by an existing
# administrator).
#
# This constant is what the handler persists. RegisterRequest.role is pinned to
# the same value below, so a request cannot even express a different one --
# persisting the constant rather than body.role means a later schema change
# cannot silently reintroduce the escalation.
PUBLIC_REGISTRATION_ROLE = "analyst"


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class LoginRequest(BaseModel):
    # Exact name, including case and whitespace, as used by registration.
    tenant_name: str = Field(min_length=2, max_length=255)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class RegisterRequest(BaseModel):
    """Public self-service registration payload.

    `role` is retained only so clients that already send the public default keep
    working. It is narrowed to that single value: `lead`, `admin`, `readonly` or
    anything else is rejected with a 422 validation error rather than being
    granted.
    """

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    tenant_name: str = Field(min_length=2, max_length=255)
    role: Literal["analyst"] = PUBLIC_REGISTRATION_ROLE


class UserResponse(BaseModel):
    id: UUID
    email: str
    role: str
    tenant_id: UUID

    model_config = {"from_attributes": True}
