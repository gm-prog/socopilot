"""Authentication endpoints (JWT with refresh cookie)."""

from fastapi import APIRouter, HTTPException, status, Response, Request
from sqlalchemy import select

from app.core.dependencies import CurrentUserDep, DbSession
from app.core.logging import get_logger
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
from app.schemas.auth import (
    PUBLIC_REGISTRATION_ROLE,
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)

settings = get_settings()
router = APIRouter(prefix="/auth", tags=["auth"])
logger = get_logger(__name__)

# Fixed valid bcrypt hash, generated once with the default passlib work factor.
# It is not a credential; it ensures a missing account incurs one verification.
DUMMY_PASSWORD_HASH = "$2b$12$mNNQr5YxJVZSj8p6pVJ4neGAG6kAGqWwzI1v/zPtokNiHfoB9yDX."


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, db: DbSession) -> TokenResponse:
    existing = await db.execute(select(Tenant).where(Tenant.name == body.tenant_name))
    if existing.scalar_one_or_none():
        logger.info("auth_register_failed", reason="tenant_exists")
        raise HTTPException(status_code=400, detail="Tenant name already exists")

    tenant = Tenant(name=body.tenant_name)
    db.add(tenant)
    await db.flush()

    # Public self-service registration always produces the least-privileged
    # role, independent of what the request body carries. RegisterRequest.role
    # is already pinned to PUBLIC_REGISTRATION_ROLE at the schema layer, so a
    # request cannot reach here with anything else; persisting the constant is
    # defence in depth, not the only guard.
    user = User(
        tenant_id=tenant.id,
        email=body.email,
        hashed_password=get_password_hash(body.password),
        role=PUBLIC_REGISTRATION_ROLE,
    )
    db.add(user)
    await db.flush()

    token = create_access_token(subject=user.id, tenant_id=tenant.id, role=user.role)
    logger.info(
        "auth_register_succeeded",
        tenant_id=str(tenant.id),
        user_id=str(user.id),
        role=user.role,
    )
    return TokenResponse(access_token=token)


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, response: Response, db: DbSession) -> TokenResponse:
    result = await db.execute(
        select(User).join(Tenant, User.tenant_id == Tenant.id).where(
            Tenant.name == body.tenant_name, User.email == body.email
        )
    )
    user = result.scalar_one_or_none()
    password_ok = verify_password(body.password, user.hashed_password if user else DUMMY_PASSWORD_HASH)
    if user is None or not password_ok or not user.is_active:
        logger.info("auth_login_failed", reason="invalid_credentials")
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
async def refresh_access_token(request: Request, db: DbSession) -> TokenResponse:
    refresh_token = request.cookies.get("soc_refresh_token")
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token missing")

    try:
        payload = validate_refresh_token(refresh_token)
        user_id: str = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=401, detail="Malformed refresh token")
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    # A deactivated account must not be able to keep minting fresh access
    # tokens from a refresh cookie issued before it was disabled.
    if not user or not user.is_active:
        logger.info("auth_refresh_failed", reason="user_not_found_or_inactive")
        raise HTTPException(status_code=401, detail="User not found or inactive")

    access_token = create_access_token(subject=user.id, tenant_id=user.tenant_id, role=user.role)
    return TokenResponse(access_token=access_token)


@router.post("/logout")
async def logout(response: Response):
    """Clear the refresh cookie.

    This is client-side only: the server keeps no token denylist, so a refresh
    cookie captured before logout stays valid until it expires. The response
    therefore does NOT claim server-side revocation. Real revocation needs a
    token-family/JTI design review (Redis-backed denylist, refresh rotation,
    and a decision on behaviour when the denylist is unavailable) and is
    deliberately out of scope here.
    """
    response.delete_cookie(key="soc_refresh_token")
    return {"detail": "Refresh cookie cleared; server-side revocation is not implemented"}


@router.get("/me", response_model=UserResponse)
async def me(current_user: CurrentUserDep) -> UserResponse:
    return current_user
