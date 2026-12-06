"""Authentication endpoints (JWT with refresh cookie)."""

import time
from uuid import uuid4

from fastapi import APIRouter, HTTPException, status, Response, Request
from sqlalchemy import select

from app.core.dependencies import CurrentUserDep, DbSession
from app.core.logging import get_logger
from app.core.rate_limit import AUTH_LIMITS, limiter
from app.core.redis import blacklist_jti, is_jti_blacklisted
from app.core.security import (
    create_access_token,
    create_refresh_token,
    validate_refresh_token,
    get_password_hash,
    verify_password,
)
from app.core.config import get_settings
from app.db.models.tenant import Tenant
from app.db.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserResponse

settings = get_settings()
router = APIRouter(prefix="/auth", tags=["auth"])
logger = get_logger(__name__)


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(AUTH_LIMITS["register"])
async def register(request: Request, body: RegisterRequest, db: DbSession) -> TokenResponse:
    existing = await db.execute(select(Tenant).where(Tenant.name == body.tenant_name))
    if existing.scalar_one_or_none():
        logger.info("auth_register_failed", reason="tenant_exists")
        raise HTTPException(status_code=400, detail="Tenant name already exists")

    tenant = Tenant(name=body.tenant_name)
    db.add(tenant)
    await db.flush()

    # Enforce standard non-admin role for public self-registration
    assigned_role = "analyst" if body.role == "admin" else body.role
    user = User(
        tenant_id=tenant.id,
        email=body.email,
        hashed_password=get_password_hash(body.password),
        role=assigned_role,
    )
    db.add(user)
    await db.flush()

    token = create_access_token(subject=user.id, tenant_id=tenant.id, role=user.role)
    logger.info("auth_register_succeeded", tenant_id=str(tenant.id), user_id=str(user.id))
    return TokenResponse(access_token=token)


# Dummy hash for the no-match login path: every login attempt performs
# exactly one bcrypt verification, so unknown-account and wrong-password
# failures cost the same and cannot be distinguished by timing. The hash
# belongs to a random throwaway secret, never to a real account.
_DUMMY_PASSWORD_HASH: str | None = None


def _verify_dummy_password(plain: str) -> bool:
    global _DUMMY_PASSWORD_HASH
    if _DUMMY_PASSWORD_HASH is None:
        _DUMMY_PASSWORD_HASH = get_password_hash(uuid4().hex)
    return verify_password(plain, _DUMMY_PASSWORD_HASH)


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, response: Response, db: DbSession) -> TokenResponse:
    # Workspace-scoped lookup: constrain the user row to the tenant named in
    # the request. Unknown workspace, unknown email in that workspace, wrong
    # password and disabled accounts all fail identically so the endpoint
    # cannot be used to enumerate workspaces or accounts.
    result = await db.execute(
        select(User)
        .join(Tenant, User.tenant_id == Tenant.id)
        .where(Tenant.name == body.tenant_name, User.email == body.email)
    )
    user = result.scalar_one_or_none()
    if user is None:
        _verify_dummy_password(body.password)
        logger.info("auth_login_failed", reason="invalid_credentials")
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not verify_password(body.password, user.hashed_password):
        logger.info("auth_login_failed", reason="invalid_credentials")
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not user.is_active:
        logger.info("auth_login_failed", reason="account_disabled", user_id=str(user.id))
        raise HTTPException(status_code=401, detail="Invalid credentials")

    access_token = create_access_token(subject=user.id, tenant_id=user.tenant_id, role=user.role)
    refresh_token = create_refresh_token(subject=user.id)

    response.set_cookie(
        key="soc_refresh_token",
        value=refresh_token,
        httponly=True,
        secure=(settings.app_env == "production"),
        samesite="lax",
        max_age=int(settings.refresh_token_expire_days * 24 * 60 * 60),
    )

    logger.info("auth_login_succeeded", tenant_id=str(user.tenant_id), user_id=str(user.id))
    return TokenResponse(access_token=access_token)


@router.post("/refresh", response_model=TokenResponse)
async def refresh_access_token(request: Request, response: Response, db: DbSession) -> TokenResponse:
    refresh_token = request.cookies.get("soc_refresh_token")
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token missing")

    try:
        payload = validate_refresh_token(refresh_token)
        jti = payload.get("jti")
        if jti and await is_jti_blacklisted(jti):
            logger.warning("auth_refresh_failed", reason="token_revoked", jti=jti)
            raise HTTPException(status_code=401, detail="Token has been revoked")

        user_id: str = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=401, detail="Malformed refresh token")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found or inactive")

    # Revoke old refresh token JTI matching remaining TTL
    exp = payload.get("exp", 0)
    remaining_ttl = max(1, int(exp - time.time()))
    if jti:
        await blacklist_jti(jti, remaining_ttl)

    access_token = create_access_token(subject=user.id, tenant_id=user.tenant_id, role=user.role)
    new_refresh_token = create_refresh_token(subject=user.id)

    response.set_cookie(
        key="soc_refresh_token",
        value=new_refresh_token,
        httponly=True,
        secure=(settings.app_env == "production"),
        samesite="lax",
        max_age=int(settings.refresh_token_expire_days * 24 * 60 * 60),
    )

    return TokenResponse(access_token=access_token)


@router.post("/logout")
async def logout(request: Request, response: Response):
    refresh_token = request.cookies.get("soc_refresh_token")
    if refresh_token:
        try:
            payload = validate_refresh_token(refresh_token)
            jti = payload.get("jti")
            exp = payload.get("exp", 0)
            if jti and exp:
                remaining_ttl = max(1, int(exp - time.time()))
                await blacklist_jti(jti, remaining_ttl)
        except Exception:
            pass  # Ignore invalid token during logout cleanup

    response.delete_cookie(
        key="soc_refresh_token",
        path="/",
        httponly=True,
        samesite="lax",
        secure=(settings.app_env == "production"),
    )
    return {"detail": "Session revoked"}


@router.get("/me", response_model=UserResponse)
async def me(current_user: CurrentUserDep) -> UserResponse:
    return current_user
