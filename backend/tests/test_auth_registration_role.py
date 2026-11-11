"""Public self-service registration must not let a caller choose its role.

These are endpoint-level tests: they drive the real POST /api/v1/auth/register
route and assert the role that was actually persisted on the User row, not
merely what the response echoed back.

Background: /auth/register creates a brand-new tenant and makes the caller its
first user, so accepting a client-supplied `lead` / `admin` value was a
self-service privilege escalation — anyone could mint a privileged account.
"""

from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from jose import jwt

from app.core.dependencies import get_db
from app.core.rate_limit import limiter
from app.core.security import AUDIENCE, ISSUER
from app.main import app
from app.schemas.auth import PUBLIC_REGISTRATION_ROLE, RegisterRequest

REGISTER_URL = "/api/v1/auth/register"


class FakeResult:
    def __init__(self, obj):
        self._obj = obj

    def scalar_one_or_none(self):
        return self._obj


class RecordingSession(SimpleNamespace):
    """Minimal async session that records what register() tried to persist."""

    def __init__(self):
        super().__init__()
        self.users: list = []
        self.tenants: list = []
        self.tenant = None
        self.execute = AsyncMock(side_effect=self._execute)
        self.flush = AsyncMock()
        self.commit = AsyncMock()
        self.rollback = AsyncMock()

    def add(self, obj):
        # A User carries hashed_password; a Tenant carries name.
        if hasattr(obj, "hashed_password"):
            self.users.append(obj)
        elif hasattr(obj, "name"):
            self.tenants.append(obj)
            self.tenant = obj

    async def _execute(self, statement):
        sql = str(statement)
        if "FROM tenants" in sql:
            # No tenant exists until register() adds one, so the
            # "tenant name already exists" guard never fires here.
            return FakeResult(self.tenant)
        return FakeResult(None)


@pytest.fixture(autouse=True)
def reset_limiter():
    """Keep the shared in-memory limiter from leaking state between cases."""
    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture
async def client():
    session = RecordingSession()

    async def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as c:
            c.session = session
            yield c
    finally:
        app.dependency_overrides.pop(get_db, None)


def payload(**overrides):
    body = {
        "email": "new-user@example.com",
        "password": "Password123!",
        "tenant_name": "role-test-tenant",
    }
    body.update(overrides)
    return body


@pytest.mark.asyncio
async def test_registration_without_a_role_persists_the_public_role(client):
    resp = await client.post(REGISTER_URL, json=payload())

    assert resp.status_code == 201
    assert resp.json().get("access_token")
    assert len(client.session.users) == 1
    assert client.session.users[0].role == PUBLIC_REGISTRATION_ROLE
    assert PUBLIC_REGISTRATION_ROLE == "analyst"


@pytest.mark.asyncio
@pytest.mark.parametrize("privileged_role", ["lead", "admin", "readonly", "superuser"])
async def test_privileged_roles_are_rejected_and_nothing_is_persisted(
    client, privileged_role
):
    resp = await client.post(REGISTER_URL, json=payload(role=privileged_role))

    assert resp.status_code == 422, (
        f"role={privileged_role!r} was accepted by public registration"
    )
    assert client.session.users == [], "a user row was persisted for a rejected role"
    assert client.session.tenants == [], "a tenant row was persisted for a rejected role"


@pytest.mark.asyncio
async def test_an_ordinary_permitted_registration_still_succeeds(client):
    resp = await client.post(REGISTER_URL, json=payload(role="analyst"))

    assert resp.status_code == 201
    assert resp.json().get("access_token")
    assert client.session.users[0].role == "analyst"


@pytest.mark.asyncio
async def test_tenant_owner_starts_at_the_least_privileged_role(client):
    """Registering creates a new tenant; its first user must not be privileged."""
    resp = await client.post(REGISTER_URL, json=payload())

    assert resp.status_code == 201
    # A brand-new tenant plus its first user, both created by this one request.
    assert len(client.session.tenants) == 1
    assert len(client.session.users) == 1

    user = client.session.users[0]
    # The role authorisation actually reads is the persisted one.
    assert user.role == "analyst"
    assert user.role not in {"lead", "admin", "readonly"}


def test_schema_guard_and_persistence_constant_agree():
    """The schema-level Literal and the value the endpoint writes must match.

    If these drift apart, a request could validate as one role while a
    different one is written, so the pair is asserted together.
    """
    field = RegisterRequest.model_fields["role"]

    assert get_args(field.annotation) == (PUBLIC_REGISTRATION_ROLE,)
    assert field.default == PUBLIC_REGISTRATION_ROLE


def _decode_access_token(token: str) -> dict:
    """Decode a registration token with the application's own settings.

    The token is only decoded and asserted on in-process; it is never
    printed or logged (a token is a credential, even a test one).
    """
    from app.core.config import get_settings

    settings = get_settings()
    return jwt.decode(
        token,
        settings.secret_key,
        algorithms=[settings.algorithm],
        audience=AUDIENCE,
        issuer=ISSUER,
    )


@pytest.mark.asyncio
async def test_registration_token_claims_carry_the_persisted_role(client):
    """The access token's role claim must match the role that was persisted.

    The endpoint mints the token from user.role — the value written to the
    User row — so token claims and persisted role must agree. A drift would
    hand the caller a bearer token whose role differs from the stored one.
    """
    resp = await client.post(REGISTER_URL, json=payload(role="analyst"))

    assert resp.status_code == 201
    token = resp.json()["access_token"]
    claims = _decode_access_token(token)

    assert claims["role"] == PUBLIC_REGISTRATION_ROLE == "analyst"
    assert claims["type"] == "access"
    # Bind the token claim to the role value that register() persisted.
    assert client.session.users[0].role == claims["role"]
