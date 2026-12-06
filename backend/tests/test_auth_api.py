"""Auth endpoint unit tests with a fake session.

The fake models the tenant-scoped login query faithfully: it resolves the user
only when the compiled statement joins tenants and its bind parameters carry
both the expected workspace name and the expected email, so an unscoped or
wrong-workspace lookup cannot accidentally authenticate.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.dependencies import get_db
from app.core.security import get_password_hash
from app.main import app

TENANT_NAME = "smoke-test-tenant"
PASSWORD = "Password123!"


class FakeResult:
    def __init__(self, obj):
        self._obj = obj

    def scalar_one_or_none(self):
        return self._obj


class FakeSession(SimpleNamespace):
    def __init__(self, user, tenant_name=TENANT_NAME):
        super().__init__()
        self.user = user
        self.tenant_name = tenant_name
        self.executed = []
        self.execute = AsyncMock(side_effect=self._execute)
        self.add = lambda _obj: None
        self.flush = AsyncMock()
        self.rollback = AsyncMock()
        self.commit = AsyncMock()

    async def _execute(self, statement):
        self.executed.append(statement)
        sql = str(statement)
        bound = {str(v) for v in statement.compile().params.values()}
        if "FROM users JOIN tenants" in sql and "WHERE tenants.name" in sql:
            # Tenant-scoped login lookup: both the workspace name and the
            # email must match the seeded values for the user to resolve.
            if self.tenant_name in bound and self.user.email in bound:
                return FakeResult(self.user)
            return FakeResult(None)
        if "FROM tenants" in sql:
            return FakeResult(None)  # registration: tenant name is free
        if "FROM users" in sql and "WHERE users.id" in sql:
            return FakeResult(self.user)
        return FakeResult(None)


def make_user():
    return SimpleNamespace(
        id=uuid4(),
        tenant_id=uuid4(),
        email="smoke-test@example.com",
        hashed_password=get_password_hash(PASSWORD),
        role="admin",
        is_active=True,
    )


def install_fake_session(fake_session):
    async def override_get_db():
        yield fake_session

    app.dependency_overrides[get_db] = override_get_db


@pytest.mark.asyncio
async def test_auth_register_login_refresh():
    user = make_user()
    fake_session = FakeSession(user)
    install_fake_session(fake_session)

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            register_resp = await client.post(
                "/api/v1/auth/register",
                json={
                    "email": user.email,
                    "password": PASSWORD,
                    "tenant_name": TENANT_NAME,
                    "role": "admin",
                },
            )
            assert register_resp.status_code == 201
            assert register_resp.json().get("access_token")

            login_resp = await client.post(
                "/api/v1/auth/login",
                json={
                    "tenant_name": TENANT_NAME,
                    "email": user.email,
                    "password": PASSWORD,
                },
            )
            assert login_resp.status_code == 200
            assert login_resp.json().get("access_token")
            assert "soc_refresh_token" in login_resp.cookies

            refresh_resp = await client.post("/api/v1/auth/refresh")
            assert refresh_resp.status_code == 200
            assert refresh_resp.json().get("access_token")
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_login_requires_workspace_and_never_looks_up_globally():
    """A missing workspace field is schema-rejected before any DB access."""
    user = make_user()
    fake_session = FakeSession(user)
    install_fake_session(fake_session)

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/auth/login",
                json={"email": user.email, "password": PASSWORD},
            )
            assert resp.status_code == 422
            assert fake_session.execute.await_count == 0
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_login_wrong_workspace_denied_like_bad_credentials():
    """The fake resolves the user only for its own tenant name and email."""
    user = make_user()
    fake_session = FakeSession(user)
    install_fake_session(fake_session)

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            wrong_workspace = await client.post(
                "/api/v1/auth/login",
                json={
                    "tenant_name": "other-workspace",
                    "email": user.email,
                    "password": PASSWORD,
                },
            )
            wrong_password = await client.post(
                "/api/v1/auth/login",
                json={
                    "tenant_name": TENANT_NAME,
                    "email": user.email,
                    "password": "WrongPass123!",
                },
            )
            unknown_email = await client.post(
                "/api/v1/auth/login",
                json={
                    "tenant_name": TENANT_NAME,
                    "email": "nobody@example.com",
                    "password": PASSWORD,
                },
            )

            for resp in (wrong_workspace, wrong_password, unknown_email):
                assert resp.status_code == 401
                assert resp.json() == {"detail": "Invalid credentials"}
    finally:
        app.dependency_overrides.pop(get_db, None)
