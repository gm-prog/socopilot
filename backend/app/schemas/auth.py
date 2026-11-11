"""Authentication schemas."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

# Public self-service registration creates a tenant and its first user, so the
# only role a caller may register with is the least-privileged one. Privileged
# accounts are provisioned by an existing admin (backend/scripts/seed_admin.py).
PUBLIC_REGISTRATION_ROLE = "analyst"


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class RegisterRequest(BaseModel):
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
