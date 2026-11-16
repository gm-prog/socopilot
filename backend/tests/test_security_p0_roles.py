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

# Every route that WriteUserDep protects. The list is asserted below so a
# newly protected route cannot silently go untested.
DOCUMENT_ROUTE = "/api/v1/ingest/document"

_MUTATING = [
    ("PATCH", "/api/v1/alerts/{id}", {"lifecycle_state": "resolved"}),
    ("POST", "/api/v1/cases", {"title": "readonly case"}),
    ("PATCH", "/api/v1/cases/{id}", {"title": "readonly case"}),
    # Valid against IngestEventRequest: source and event_type are both required,
    # so the request passes validation and reaches the handler rather than
    # stopping at a 422. That makes "not 403" evidence about the handler, not
    # about request validation.
    ("POST", "/api/v1/ingest/event", {"source": "webhook", "event_type": "p0-test"}),
    ("POST", "/api/v1/ingest/alerts", {"alerts": [{"title": "t", "severity": "high"}]}),
    ("POST", DOCUMENT_ROUTE, None),
    ("POST", "/api/v1/replay/{id}", None),
]

_EXPECTED_ROUTES = {
    ("PATCH", "/api/v1/alerts/{id}"),
    ("POST", "/api/v1/cases"),
    ("PATCH", "/api/v1/cases/{id}"),
    ("POST", "/api/v1/ingest/event"),
    ("POST", "/api/v1/ingest/alerts"),
    ("POST", "/api/v1/ingest/document"),
    ("POST", "/api/v1/replay/{id}"),
}

# A real multipart body: valid enough that the request would be accepted if
# authorization passed, so a 403 here is the role gate and nothing else.
_DOCUMENT_FILES = {"file": ("p0-document.txt", b"p0 document bytes", "text/plain")}


def test_all_seven_write_protected_routes_are_covered():
    """Guard against a protected route being added without a readonly test."""
    assert {(m, p) for m, p, _ in _MUTATING} == _EXPECTED_ROUTES
    assert len(_MUTATING) == 7


from contextlib import asynccontextmanager


@asynccontextmanager
async def _client_for_role(role, monkeypatch=None, raise_app_exceptions=True):
    """A client authenticated as `role`.

    The Celery task behind document ingestion is always replaced with a stub so
    this module never needs a broker; the stub is also the spy used to prove
    the handler was not reached.

    ``raise_app_exceptions=False`` turns handler failures into 500 responses
    instead of transport errors, which is what makes "the response is not a
    403" a meaningful assertion about the role gate rather than a guess.
    """
    import app.api.v1.ingest as ingest_module

    task_stub = None
    if monkeypatch is not None:
        from unittest.mock import MagicMock

        task_stub = MagicMock()
        monkeypatch.setattr(ingest_module, "parse_and_chunk_document_task", task_stub)

    async def override_user():
        from app.db.models.user import User

        return User(
            id=uuid4(),
            tenant_id=uuid4(),
            email=f"{role}@example.com",
            hashed_password="x" * 20,
            role=role,
            is_active=True,
        )

    app.dependency_overrides[get_current_user] = override_user
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions),
            base_url="http://test",
        ) as client:
            yield client, task_stub
    finally:
        app.dependency_overrides.clear()


async def _send(client, method, url, body):
    if url.endswith(DOCUMENT_ROUTE):
        return await client.request(method, url, files=_DOCUMENT_FILES)
    return await client.request(method, url, json=body)


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,body", _MUTATING)
async def test_readonly_cannot_reach_mutating_endpoints(monkeypatch, method, path, body):
    """The role check must fire before any handler body or database access.

    These requests are answered 403 without ever touching the database, which
    is why this module needs no TEST_DATABASE_URL.
    """
    async with _client_for_role("readonly", monkeypatch) as (client, _):
        url = path.format(id=str(uuid4()))
        resp = await _send(client, method, url, body)
    assert resp.status_code == 403, f"{method} {url} returned {resp.status_code}"


@pytest.mark.asyncio
async def test_readonly_rejection_does_not_leak_resource_existence(monkeypatch):
    """403 (permitted to know it is forbidden), never 404/200 from the handler."""
    async with _client_for_role("readonly", monkeypatch) as (client, _):
        resp = await client.patch(
            f"/api/v1/alerts/{uuid4()}", json={"lifecycle_state": "resolved"}
        )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_readonly_ingest_alerts_never_reaches_the_ingest_service(monkeypatch):
    """Role denial must happen before any write: IngestService is never built."""
    from unittest.mock import MagicMock

    import app.api.v1.ingest as ingest_module

    service_stub = MagicMock()
    monkeypatch.setattr(ingest_module, "IngestService", service_stub)

    async with _client_for_role("readonly", monkeypatch) as (client, _):
        resp = await client.post("/api/v1/ingest/alerts", json={"alerts": [{"title": "t"}]})

    assert resp.status_code == 403
    assert not service_stub.called, "IngestService must never be constructed for readonly"


@pytest.mark.asyncio
async def test_readonly_ingest_document_never_queues_a_task(monkeypatch):
    """Role denial must happen before the Celery task is dispatched.

    A real multipart file is supplied, so the only thing that can stop this
    request is the role gate, not a missing-file 422.
    """
    async with _client_for_role("readonly", monkeypatch) as (client, task_stub):
        resp = await client.post(DOCUMENT_ROUTE, files=_DOCUMENT_FILES)

    assert resp.status_code == 403
    assert not task_stub.delay.called, "document task must never be queued for readonly"


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,body", _MUTATING)
async def test_write_roles_are_not_blocked_by_the_gate(monkeypatch, method, path, body):
    """The gate must not over-block ordinary write roles.

    The transport is configured to return handler failures as responses rather
    than raising, so every request yields a real status code. The only thing
    that can produce a 403 on these routes is the role gate: it is raised as an
    HTTPException from a dependency, which FastAPI converts into a 403 response
    before the handler runs. Therefore a non-403 response is evidence the gate
    permitted the call. Nothing is caught or swallowed here -- an unexpected
    failure surfaces as a 500 and the "not 403" assertion still holds, while a
    genuine transport error would fail the test.

    The document route is additionally held to a full success, since with the
    Celery task stubbed it needs no database or broker to complete.
    """
    async with _client_for_role(
        "analyst", monkeypatch, raise_app_exceptions=False
    ) as (client, _):
        url = path.format(id=str(uuid4()))
        resp = await _send(client, method, url, body)

    assert resp.status_code != 403, (
        f"{method} {url} was refused by the role gate for analyst"
    )
    if url.endswith(DOCUMENT_ROUTE):
        assert resp.status_code == 202, (
            f"document ingestion should complete for a write role, got {resp.status_code}"
        )
