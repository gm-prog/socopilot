"""P0 security regression suite -- no database required.

Fast-feedback coverage for the parts of the P0 package that can be verified
without PostgreSQL, so the default ``pytest`` run (which has no database)
still gates the security behaviour:

* ``RegisterRequest`` refuses every role above ``analyst`` at validation time;
* ``require_roles`` enforces the read/write split;
* ``readonly`` callers are refused at every mutating endpoint.

The database-backed, two-tenant side of the same controls lives in
``test_security_p0_db.py``.
"""

import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

from pydantic import ValidationError

from app.core.dependencies import WriteUserDep, get_current_user, require_roles
from app.main import app
from app.schemas.auth import PUBLIC_REGISTRATION_ROLE, RegisterRequest

# --------------------------------------------------------------------------
# public registration -- schema layer
# --------------------------------------------------------------------------


def _payload(**overrides):
    payload = {
        "email": "p0-role@example.com",
        "password": "Password123!",
        "tenant_name": "p0-role-tenant",
    }
    payload.update(overrides)
    return payload


@pytest.mark.parametrize("role", ["admin", "lead", "readonly", "superuser", "Analyst"])
def test_register_request_rejects_any_role_above_analyst(role):
    with pytest.raises(ValidationError):
        RegisterRequest(**_payload(role=role))


def test_register_request_defaults_to_analyst():
    assert RegisterRequest(**_payload()).role == "analyst"


def test_register_request_accepts_explicit_analyst():
    assert RegisterRequest(**_payload(role="analyst")).role == "analyst"


def test_public_registration_role_constant_is_the_least_privileged_role():
    """A future edit widening the schema must not silently widen the handler."""
    assert PUBLIC_REGISTRATION_ROLE == "analyst"


# --------------------------------------------------------------------------
# require_roles
# --------------------------------------------------------------------------


def _user(role):
    return SimpleNamespace(id=uuid4(), tenant_id=uuid4(), role=role, is_active=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["analyst", "lead", "admin"])
async def test_write_roles_pass_the_write_gate(role):
    checker = require_roles("analyst", "lead", "admin")
    user = _user(role)
    assert await checker(user) is user


@pytest.mark.asyncio
async def test_readonly_is_rejected_by_the_write_gate():
    from fastapi import HTTPException

    checker = require_roles("analyst", "lead", "admin")
    with pytest.raises(HTTPException) as excinfo:
        await checker(_user("readonly"))
    assert excinfo.value.status_code == 403


@pytest.mark.asyncio
async def test_unknown_role_is_rejected_by_the_write_gate():
    from fastapi import HTTPException

    checker = require_roles("analyst", "lead", "admin")
    with pytest.raises(HTTPException) as excinfo:
        await checker(_user("intern"))
    assert excinfo.value.status_code == 403


@pytest.mark.asyncio
async def test_write_user_dep_is_backed_by_a_role_check():
    """Guards against WriteUserDep being flattened to any-authenticated-user.

    Behavioural rather than structural: pull the actual dependency out of the
    annotation and confirm the installed gate refuses ``readonly``.
    """
    from typing import get_args

    from fastapi import HTTPException

    _, dependency = get_args(WriteUserDep)
    checker = getattr(dependency, "dependency", None)
    assert callable(checker), "WriteUserDep must wrap a callable dependency"

    with pytest.raises(HTTPException) as excinfo:
        await checker(_user("readonly"))
    assert excinfo.value.status_code == 403


# --------------------------------------------------------------------------
# readonly callers are refused at every mutating endpoint
# --------------------------------------------------------------------------

_MUTATING = [
    ("PATCH", "/api/v1/alerts/{id}", {"lifecycle_state": "resolved"}),
    ("POST", "/api/v1/cases", {"title": "readonly case"}),
    ("PATCH", "/api/v1/cases/{id}", {"title": "readonly case"}),
    ("POST", "/api/v1/ingest/event", {"source": "webhook", "payload": {}}),
    ("POST", "/api/v1/replay/{id}", None),
]


from contextlib import asynccontextmanager


@asynccontextmanager
async def _readonly_client():
    """A client authenticated as a ``readonly`` user of an arbitrary tenant."""

    async def override_user():
        from app.db.models.user import User

        return User(
            id=uuid4(),
            tenant_id=uuid4(),
            email="readonly@example.com",
            hashed_password="x" * 20,
            role="readonly",
            is_active=True,
        )

    app.dependency_overrides[get_current_user] = override_user
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,body", _MUTATING)
async def test_readonly_cannot_reach_mutating_endpoints(method, path, body):
    """The role check must fire before any handler body or database access.

    These requests are answered 403 without ever touching the database, which
    is why this module needs no TEST_DATABASE_URL.
    """
    async with _readonly_client() as client:
        url = path.format(id=str(uuid4()))
        resp = await client.request(method, url, json=body)
    assert resp.status_code == 403, f"{method} {url} returned {resp.status_code}"


@pytest.mark.asyncio
async def test_readonly_rejection_does_not_leak_resource_existence():
    """403 (permitted to know it is forbidden), never 404/200 from the handler."""
    async with _readonly_client() as client:
        resp = await client.patch(
            f"/api/v1/alerts/{uuid4()}", json={"lifecycle_state": "resolved"}
        )
    assert resp.status_code == 403
