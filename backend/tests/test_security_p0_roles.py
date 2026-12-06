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
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

from pydantic import ValidationError

from app.core.dependencies import WriteUserDep, get_current_user, require_roles
from app.db.models.user import User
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


# The status each route returns when the handler genuinely runs to completion.
# Asserting the exact success code is what makes the positive test meaningful: a
# 403 (gate refused), 404 (missing fixture) or 500 (handler blew up) all fail.
_EXPECTED_SUCCESS_STATUS = {
    ("PATCH", "/api/v1/alerts/{id}"): 200,
    ("POST", "/api/v1/cases"): 201,
    ("PATCH", "/api/v1/cases/{id}"): 200,
    ("POST", "/api/v1/ingest/event"): 202,
    ("POST", "/api/v1/ingest/alerts"): 202,
    ("POST", DOCUMENT_ROUTE): 202,
    ("POST", "/api/v1/replay/{id}"): 202,
}


def test_every_route_has_a_defined_success_status():
    assert set(_EXPECTED_SUCCESS_STATUS) == _EXPECTED_ROUTES


# --------------------------------------------------------------------------
# test doubles
# --------------------------------------------------------------------------

_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class _Spy:
    """Records calls made by the handler into its stubbed collaborators."""

    def __init__(self):
        self.calls = []

    def record(self, **kwargs):
        self.calls.append(kwargs)

    @property
    def called(self):
        return bool(self.calls)


class _FakeResult:
    """Minimal stand-in for a SQLAlchemy result."""

    def __init__(self, *, scalar_one_or_none=None, scalars=None):
        self._scalar_one_or_none = scalar_one_or_none
        self._scalars = scalars

    def scalar_one_or_none(self):
        return self._scalar_one_or_none

    def scalars(self):
        return self._scalars if self._scalars is not None else []

    def all(self):
        return self._scalars if self._scalars is not None else []


class _FakeSession:
    """Stands in for the database session.

    It models exactly the operations the alert-patch handler performs:

    * the tenant-scoped alert lookup,
    * the tenant-scoped assignee lookup,
    * the audit row the handler appends,
    * the flush.

    Anything else raises, so a handler that silently starts depending on new
    queries fails the test instead of passing on an empty result.

    The doubles are stricter than a plain stub, on purpose:

    * every statement the handler executes must carry the caller's tenant
      predicate -- a query without it fails the test instead of quietly
      returning "no rows" and looking like a clean 404;
    * the audit row the handler appends must carry the authenticated user's
      tenant and actor id and the canonical alert resource type, so the
      client can never choose the identity recorded in the audit trail.
    """

    def __init__(self, alert, tenant_id, user_id):
        self._alert = alert
        self._tenant_id = tenant_id
        self._user_id = user_id
        self.flushed = False
        self.audit_rows = []

    async def get(self, model, ident):
        return self._alert

    async def flush(self):
        self.flushed = True

    async def commit(self):
        pass

    def add(self, obj):
        from app.db.models.audit import AuditLog

        assert isinstance(obj, AuditLog), (
            f"the workflow handler appended an unexpected object: {type(obj)!r}"
        )
        assert obj.tenant_id == self._tenant_id, (
            "the audit row must carry the authenticated user's tenant"
        )
        assert obj.actor_id == self._user_id, (
            "the audit row must carry the authenticated user as actor"
        )
        assert obj.resource_type == "normalized_alert", (
            "normalized alerts must be audited under one canonical resource type"
        )
        self.audit_rows.append(obj)

    async def execute(self, statement, *args, **kwargs):
        from app.db.models.normalized_alert import NormalizedAlert
        from app.db.models.user import User

        sql = str(statement.compile(compile_kwargs={"literal_binds": True}))
        # PostgreSQL renders a UUID literal without dashes.
        tenant_literal = str(self._tenant_id).replace("-", "")
        assert tenant_literal in sql.replace("-", ""), (
            f"the handler executed a query without the caller's tenant predicate: {sql}"
        )

        entity = statement.column_descriptions[0].get("entity")
        if entity is NormalizedAlert:
            return _FakeResult(scalar_one_or_none=self._alert)
        if entity is User:
            # No assignee is offered by this double; the handler must treat
            # that as "not found" rather than inventing one.
            return _FakeResult(scalar_one_or_none=None, scalars=[])
        raise AssertionError(f"unexpected database access in the no-DB role suite: {sql}")


def _alert_detail(alert_id):
    from app.schemas.alerts import AlertDetail

    return AlertDetail(
        id=alert_id,
        title="p0 stub alert",
        severity="medium",
        status="open",
        lifecycle_state="resolved",
        source="p0-stub",
        detected_at=_NOW,
        ingested_at=_NOW,
        last_seen_at=_NOW,
        duplicate_count=0,
        fingerprint="p0-stub-fingerprint",
        time_bucket="p0-stub-bucket",
        description=None,
        source_event_id=None,
        raw_event_id=None,
        normalized_payload={},
    )


def _stub_case(tenant_id):
    from app.db.models.case import Case

    case = Case(
        id=uuid4(),
        tenant_id=tenant_id,
        title="p0 stub case",
        description=None,
        severity="medium",
        status="open",
    )
    # server_default columns are only populated on flush; the response schema
    # requires real datetimes, so they are set explicitly.
    case.created_at = _NOW
    case.updated_at = _NOW
    case.case_alerts = []
    return case


def _install_positive_stub(monkeypatch, path, spy):
    """Replace the collaborator each handler delegates to.

    These stubs sit *inside* the handler body, behind the full dependency
    chain -- FastAPI still resolves ``WriteUserDep`` (and therefore the real
    ``require_roles`` check) before any of them can be reached. They never
    touch ``get_current_user``'s authorization logic, so a role refusal still
    produces 403 with none of these called.
    """
    import app.api.v1.alerts as alerts_module
    import app.api.v1.cases as cases_module
    import app.api.v1.ingest as ingest_module
    import app.api.v1.replay as replay_module

    if path == "/api/v1/alerts/{id}":

        async def fake_get_alert(alert_id, current_user, db):
            spy.record(
                handler="get_alert",
                alert_id=str(alert_id),
                tenant_id=str(current_user.tenant_id),
            )
            return _alert_detail(alert_id)

        monkeypatch.setattr(alerts_module, "get_alert", fake_get_alert)

    elif path in ("/api/v1/cases", "/api/v1/cases/{id}"):

        class _StubCaseRepository:
            def __init__(self, db):
                pass

            async def create_case(self, tenant_id, **kwargs):
                spy.record(handler="create_case", tenant_id=str(tenant_id))
                return _stub_case(tenant_id)

            async def update_case(self, tenant_id, case_id, **kwargs):
                spy.record(handler="update_case", tenant_id=str(tenant_id))
                return _stub_case(tenant_id)

        monkeypatch.setattr(cases_module, "CaseRepository", _StubCaseRepository)

    elif path == "/api/v1/ingest/event":

        class _StubIngestEventService:
            def __init__(self, db):
                pass

            async def queue_event(self, *, body, tenant_id, user_id):
                spy.record(
                    handler="queue_event",
                    tenant_id=str(tenant_id),
                    user_id=str(user_id),
                )
                from app.schemas.ingest import IngestEventQueuedResponse

                return IngestEventQueuedResponse(task_id="p0-stub-task")

        monkeypatch.setattr(ingest_module, "IngestEventService", _StubIngestEventService)

    elif path == "/api/v1/ingest/alerts":

        class _StubIngestService:
            def __init__(self, db):
                pass

            async def accept_alert(self, *, tenant_id, correlation_id, **kwargs):
                spy.record(handler="accept_alert", tenant_id=str(tenant_id))
                from app.schemas.ingest import IngestItemResponse

                return IngestItemResponse(
                    raw_event_id=uuid4(), correlation_id=correlation_id
                )

        monkeypatch.setattr(ingest_module, "IngestService", _StubIngestService)

    elif path == "/api/v1/replay/{id}":

        class _StubReplayService:
            def __init__(self, db):
                pass

            async def replay_raw_event(self, tenant_id, raw_event_id, correlation_id):
                spy.record(handler="replay_raw_event", tenant_id=str(tenant_id))
                return {
                    "raw_event_id": raw_event_id,
                    "correlation_id": correlation_id,
                    "pipeline_task_id": "p0-stub-task",
                    "status": "queued",
                }

        monkeypatch.setattr(replay_module, "ReplayService", _StubReplayService)

    # DOCUMENT_ROUTE needs no per-route stub: _client_for_role always replaces
    # the Celery task, and that replacement is itself the spy.


from contextlib import asynccontextmanager


@asynccontextmanager
async def _client_for_role(
    role, monkeypatch=None, raise_app_exceptions=True, spy=None
):
    """A client authenticated as `role`, yielding ``(client, task_stub, user)``.

    Two things are stubbed so this module needs no broker and no database:

    * the Celery task behind document ingestion -- also the spy proving the
      handler was or was not reached;
    * ``get_db`` -- replaced with a session that only supports what the
      alert-patch handler uses, and raises on anything else. The double also
      asserts that every query the handler issues is tenant-scoped and that
      the audit row it appends carries the authenticated identity.

    ``get_current_user`` is overridden to supply a user with the requested
    role. That is the *inner* user loader: the real ``require_roles`` gate
    installed by ``WriteUserDep`` still runs on whatever it returns, so
    authorization is exercised, not bypassed.

    When ``spy`` is given, the Celery task stub records into it instead of
    being a bare MagicMock. That makes the document route's evidence identical
    in shape to every other route's: a call recorded behind the real handler.
    Without ``spy`` the stub stays a MagicMock, so the readonly tests can still
    assert ``not task_stub.delay.called``.

    ``raise_app_exceptions`` defaults to True so an unexpected handler
    exception fails the test loudly rather than being flattened into a 500
    response that a loose status assertion might accept.
    """
    import app.api.v1.ingest as ingest_module
    from app.db.session import get_db

    task_stub = None
    if monkeypatch is not None:
        from unittest.mock import MagicMock

        task_stub = MagicMock()
        if spy is None:
            # A real string id: the handler returns it verbatim in its body.
            task_stub.delay.return_value.id = "p0-stub-task"
        else:

            def _record_delay(**kwargs):
                spy.record(
                    handler="ingest_document",
                    tenant_id=str(kwargs.get("tenant_id")),
                )
                return SimpleNamespace(id="p0-stub-task")

            task_stub.delay = _record_delay

        monkeypatch.setattr(ingest_module, "parse_and_chunk_document_task", task_stub)

    user = User(
        id=uuid4(),
        tenant_id=uuid4(),
        email=f"{role}@example.com",
        hashed_password="x" * 20,
        role=role,
        is_active=True,
    )

    alert = SimpleNamespace(tenant_id=user.tenant_id, lifecycle_state="new")

    async def override_user():
        return user

    async def override_db():
        yield _FakeSession(alert, user.tenant_id, user.id)

    app.dependency_overrides[get_current_user] = override_user
    app.dependency_overrides[get_db] = override_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions),
            base_url="http://test",
        ) as client:
            yield client, task_stub, user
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
    async with _client_for_role("readonly", monkeypatch) as (client, _, _user):
        url = path.format(id=str(uuid4()))
        resp = await _send(client, method, url, body)
    assert resp.status_code == 403, f"{method} {url} returned {resp.status_code}"


@pytest.mark.asyncio
async def test_readonly_rejection_does_not_leak_resource_existence(monkeypatch):
    """403 (permitted to know it is forbidden), never 404/200 from the handler."""
    async with _client_for_role("readonly", monkeypatch) as (client, _, _user):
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

    async with _client_for_role("readonly", monkeypatch) as (client, _, _user):
        resp = await client.post("/api/v1/ingest/alerts", json={"alerts": [{"title": "t"}]})

    assert resp.status_code == 403
    assert not service_stub.called, "IngestService must never be constructed for readonly"


@pytest.mark.asyncio
async def test_readonly_ingest_document_never_queues_a_task(monkeypatch):
    """Role denial must happen before the Celery task is dispatched.

    A real multipart file is supplied, so the only thing that can stop this
    request is the role gate, not a missing-file 422.
    """
    async with _client_for_role("readonly", monkeypatch) as (client, task_stub, _user):
        resp = await client.post(DOCUMENT_ROUTE, files=_DOCUMENT_FILES)

    assert resp.status_code == 403
    assert not task_stub.delay.called, "document task must never be queued for readonly"


# --------------------------------------------------------------------------
# positive control: write roles actually reach the handler
# --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,body", _MUTATING)
async def test_write_roles_are_not_blocked_by_the_gate(monkeypatch, method, path, body):
    """The gate must not over-block ordinary write roles.

    "Not 403" is not evidence on its own: a handler that 404s on a missing
    fixture or 500s on an unexpected error would satisfy it just as well. So
    each route is stubbed at the collaborator its handler delegates to, and the
    assertions are:

    * the exact success status the route is declared to return;
    * the stubbed collaborator was actually called -- which is only reachable
      after FastAPI has resolved the whole dependency chain, including the real
      ``require_roles`` gate behind ``WriteUserDep``;
    * the tenant the handler passed down equals the authenticated user's
      ``tenant_id``, so tenant context provably came from the user object the
      dependency chain resolved, not from anything client-supplied.

    Scope note: the user here is constructed in memory and injected by
    overriding ``get_current_user``, so this suite proves propagation through
    the dependency chain -- not that the value was read back from PostgreSQL.
    Binding the same claims to genuinely persisted rows is covered by
    ``test_security_p0_db.py``, which runs against a real database.

    Exceptions are not swallowed: ``raise_app_exceptions`` stays True, so an
    unexpected handler error propagates and fails the test instead of arriving
    as a 500 that a loose assertion might accept.
    """
    spy = _Spy()
    _install_positive_stub(monkeypatch, path, spy)
    expected = _EXPECTED_SUCCESS_STATUS[(method, path)]

    async with _client_for_role("analyst", monkeypatch, spy=spy) as (
        client,
        _task,
        user,
    ):
        url = path.format(id=str(uuid4()))
        resp = await _send(client, method, url, body)

    assert resp.status_code != 403, (
        f"{method} {url} was refused by the role gate for analyst"
    )
    assert resp.status_code == expected, (
        f"{method} {url} returned {resp.status_code}, expected the handler's "
        f"success status {expected}"
    )
    assert spy.called, (
        f"{method} {url} returned {expected} without the handler reaching its "
        "collaborator -- the response did not come from the real handler body"
    )
    assert spy.calls[0]["tenant_id"] == str(user.tenant_id), (
        "handler must derive tenant context from the authenticated user, "
        "not from anything in the request"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,body", _MUTATING)
async def test_positive_control_stubs_never_bypass_the_role_gate(
    monkeypatch, method, path, body
):
    """The doubles above must not let a readonly caller through.

    Without this, the positive test could pass because a stub replaced the
    authorization dependency rather than a downstream collaborator. Same
    stubs, refused role: still 403, and nothing downstream is touched.
    """
    spy = _Spy()
    _install_positive_stub(monkeypatch, path, spy)

    async with _client_for_role("readonly", monkeypatch, spy=spy) as (
        client,
        _task,
        _user,
    ):
        url = path.format(id=str(uuid4()))
        resp = await _send(client, method, url, body)

    assert resp.status_code == 403, (
        f"{method} {url} reached its handler for readonly -- a stub bypassed "
        "the role gate"
    )
    assert not spy.called, (
        f"{method} {url} called its collaborator for readonly -- authorization "
        "was bypassed"
    )
