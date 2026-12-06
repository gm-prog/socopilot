"""Analyst alert workflow -- database-backed, two tenants.

This module is the acceptance suite for the M4.1 milestone. It exercises the
real PostgreSQL schema (created from the ORM metadata) with two tenants, real
tenant predicates in the routes, and a real transaction around every
mutation.

What is proven here
-------------------
* listing and detail are tenant-scoped; a foreign alert id is a 404;
* ``readonly`` callers cannot mutate anything;
* assignment distinguishes *omitted* / *uuid* / *null*, only accepts active
  same-tenant analysts, and rejects foreign/inactive/unknown assignees
  without telling the caller which case it was;
* lifecycle transitions keep ``closed_at`` consistent (set on close, cleared
  on reopen);
* every meaningful mutation writes exactly one audit event with the right
  action, the server-derived actor/tenant, and no analyst-note content;
* the audit history endpoint returns only the requested alert's events, in a
  deterministic order, with bounded pagination;
* a failing audit write rolls the mutation back with it.

Requires a disposable PostgreSQL:

* ``TEST_DATABASE_URL``        -- ``postgresql://...`` (sync, psycopg2)
* ``TEST_DATABASE_URL_ASYNC``  -- optional ``postgresql+asyncpg://...``;
  derived from ``TEST_DATABASE_URL`` when absent.

Skipped when ``TEST_DATABASE_URL`` is absent -- but never silently in CI:
the "P0 security tenant-isolation tests" step in .github/workflows/ci.yml
supplies the variable and fails the build if a database-backed module is
skipped rather than run.
"""

import os
import sys
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="requires TEST_DATABASE_URL (disposable PostgreSQL)",
    ),
]

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)


def _async_url() -> str:
    """Asyncpg URL for the same database as TEST_DATABASE_URL."""
    explicit = os.environ.get("TEST_DATABASE_URL_ASYNC")
    if explicit:
        return explicit
    base = os.environ["TEST_DATABASE_URL"]
    for sync_scheme in ("postgresql://", "postgresql+psycopg2://"):
        if base.startswith(sync_scheme):
            return base.replace(sync_scheme, "postgresql+asyncpg://", 1)
    raise RuntimeError(
        "cannot derive an async URL from TEST_DATABASE_URL; set TEST_DATABASE_URL_ASYNC"
    )


# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def schema():
    """Create the schema in the disposable database, then drop it."""
    from sqlalchemy import create_engine, text

    from app.db import models  # noqa: F401  -- registers every model
    from app.db.base import Base

    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    with engine.begin() as conn:
        # NormalizedAlert.embedding is a pgvector column with an HNSW index.
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def seed(schema):
    """Two tenants with users, alerts and pre-existing audit rows.

    Function-scoped on purpose: every test gets pristine tenants, users and
    alerts, so a workflow change in one test can never influence the next
    one (the audit table is shared, but every test filters on its own
    freshly created ids).
    """
    from sqlalchemy.orm import sessionmaker

    from app.db.models.audit import AuditLog
    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.tenant import Tenant
    from app.db.models.user import User

    Session = sessionmaker(bind=schema, expire_on_commit=False)
    now = datetime.now(UTC)

    tenant_a, tenant_b = uuid4(), uuid4()
    analyst_a, lead_a = uuid4(), uuid4()
    readonly_a, inactive_a = uuid4(), uuid4()
    analyst_b = uuid4()

    alert_plain = uuid4()          # untouched workflow alert
    alert_assigned = uuid4()       # already assigned to analyst_a
    alert_closed = uuid4()         # resolved, closed_at set
    alert_notes = uuid4()          # carries notes and tags
    alert_other = uuid4()          # second alert of tenant A (audit filtering)
    alert_foreign = uuid4()        # tenant B alert (cross-tenant probes)

    with Session() as s:
        s.add(Tenant(id=tenant_a, name=f"m41-a-{uuid4().hex[:8]}"))
        s.add(Tenant(id=tenant_b, name=f"m41-b-{uuid4().hex[:8]}"))
        s.flush()

        def _user(user_id, tenant_id, role, active=True, email=None):
            s.add(
                User(
                    id=user_id,
                    tenant_id=tenant_id,
                    email=email or f"user-{uuid4().hex[:8]}@example.com",
                    hashed_password="x" * 20,
                    role=role,
                    is_active=active,
                )
            )

        _user(analyst_a, tenant_a, "analyst")
        _user(lead_a, tenant_a, "lead")
        _user(readonly_a, tenant_a, "readonly")
        _user(inactive_a, tenant_a, "analyst", active=False)
        _user(analyst_b, tenant_b, "analyst")
        s.flush()

        def _alert(alert_id, tenant_id, title, **kwargs):
            alert = NormalizedAlert(
                id=alert_id,
                tenant_id=tenant_id,
                fingerprint=uuid4().hex,
                time_bucket="m41-bucket",
                source="webhook",
                title=title,
                severity="high",
                status="NORMALIZED",
                detected_at=now,
                ingested_at=now,
                last_seen_at=now,
                duplicate_count=1,
                normalized_payload={"rule": "test-rule"},
                lifecycle_state="new",
                tags=[],
            )
            for key, value in kwargs.items():
                setattr(alert, key, value)
            s.add(alert)
            return alert

        _alert(alert_plain, tenant_a, "A plain alert")
        _alert(
            alert_assigned,
            tenant_a,
            "A already assigned alert",
            assigned_to=analyst_a,
            assigned_at=now - timedelta(minutes=5),
        )
        _alert(
            alert_closed,
            tenant_a,
            "A resolved alert",
            lifecycle_state="resolved",
            closed_at=now - timedelta(minutes=30),
        )
        _alert(
            alert_notes,
            tenant_a,
            "An alert with notes",
            analyst_notes="initial note",
            tags=["phishing"],
        )
        _alert(alert_other, tenant_a, "Another alert of tenant A")
        _alert(alert_foreign, tenant_b, "An alert of tenant B")
        s.flush()

        # Pre-existing audit rows that must never leak into the history of
        # `alert_plain`:
        #  * another alert of the same tenant,
        #  * another resource type with the same resource id,
        #  * another tenant's row for the very same alert id.
        s.add(
            AuditLog(
                tenant_id=tenant_a,
                actor_id=analyst_a,
                action="alert.lifecycle_changed",
                resource_type="normalized_alert",
                resource_id=alert_other,
                metadata_={"from": "new", "to": "triaged"},
            )
        )
        s.add(
            AuditLog(
                tenant_id=tenant_a,
                actor_id=analyst_a,
                action="case.created",
                resource_type="case",
                resource_id=alert_plain,
                metadata_={"note": "not an alert event"},
            )
        )
        s.add(
            AuditLog(
                tenant_id=tenant_b,
                actor_id=analyst_b,
                action="alert.lifecycle_changed",
                resource_type="normalized_alert",
                resource_id=alert_plain,
                metadata_={"from": "new", "to": "resolved"},
            )
        )
        # A legacy row written before the metadata sanitiser existed: it
        # carries keys the write path would now drop. Reading it back must
        # not hand those values to a client.
        s.add(
            AuditLog(
                tenant_id=tenant_a,
                actor_id=analyst_a,
                action="alert.notes_changed",
                resource_type="normalized_alert",
                resource_id=alert_other,
                metadata_={
                    "to_length": 12,
                    "note": "legacy secret note body",
                    "api_key": "sk-live-legacy-key",
                    "raw_payload": {"secret": "legacy"},
                },
            )
        )
        s.commit()

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "analyst_a": analyst_a,
        "lead_a": lead_a,
        "readonly_a": readonly_a,
        "inactive_a": inactive_a,
        "analyst_b": analyst_b,
        "alert_plain": alert_plain,
        "alert_assigned": alert_assigned,
        "alert_closed": alert_closed,
        "alert_notes": alert_notes,
        "alert_other": alert_other,
        "alert_foreign": alert_foreign,
    }


@pytest.fixture
async def client_factory(seed):
    """AsyncClient bound to the disposable database.

    Only the authenticated-user dependency is overridden: every tenant
    predicate, every audit filter and the real transaction are exercised.
    """
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.dependencies import get_current_user, get_db
    from app.db.models.user import User
    from app.main import app

    engine = create_async_engine(_async_url())
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
    clients = []

    def _make(user_id, tenant_id, role):
        async def override_db():
            # Mirrors app.db.session.get_db: commit on success, roll back when
            # the endpoint raised.
            async with SessionLocal() as session:
                try:
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise

        async def override_user():
            return User(
                id=user_id,
                tenant_id=tenant_id,
                email=f"{role}-{uuid4().hex[:8]}@example.com",
                hashed_password="x" * 20,
                role=role,
                is_active=True,
            )

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_current_user] = override_user
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        clients.append(client)
        return client

    yield _make

    for client in clients:
        await client.aclose()
    app.dependency_overrides.clear()
    await engine.dispose()


@pytest.fixture
def sync_session(schema):
    from sqlalchemy.orm import sessionmaker

    Session = sessionmaker(bind=schema, expire_on_commit=False)
    with Session() as s:
        yield s


def _alert_row(session, alert_id):
    from app.db.models.normalized_alert import NormalizedAlert

    session.expire_all()
    return session.get(NormalizedAlert, alert_id)


def _audit_rows(session, resource_id, tenant_id):
    from app.db.models.audit import AuditLog

    session.expire_all()
    return (
        session.query(AuditLog)
        .filter(
            AuditLog.resource_id == resource_id,
            AuditLog.tenant_id == tenant_id,
            AuditLog.resource_type == "normalized_alert",
        )
        .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
        .all()
    )


# --------------------------------------------------------------------------
# 1-3: listing, tenant-scoped detail, cross-tenant access
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_listing_returns_the_callers_tenant_alerts(client_factory, seed):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.get("/api/v1/alerts", params={"page_size": 100})

    assert resp.status_code == 200
    body = resp.json()
    ids = {item["id"] for item in body["items"]}
    assert str(seed["alert_plain"]) in ids
    assert str(seed["alert_foreign"]) not in ids, "another tenant's alert leaked"
    assert body["total"] == len(body["items"])


@pytest.mark.asyncio
async def test_detail_is_tenant_scoped(client_factory, seed):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.get(f"/api/v1/alerts/{seed['alert_plain']}")

    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == str(seed["alert_plain"])
    assert body["title"] == "A plain alert"
    assert body["iocs"] == []


@pytest.mark.asyncio
async def test_cross_tenant_alert_is_not_found(client_factory, seed):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.get(f"/api/v1/alerts/{seed['alert_foreign']}")

    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_cross_tenant_alert_cannot_be_mutated(client_factory, seed, sync_session):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_foreign']}",
        json={"lifecycle_state": "resolved"},
    )

    assert resp.status_code == 404
    foreign = _alert_row(sync_session, seed["alert_foreign"])
    assert foreign.lifecycle_state == "new"
    assert foreign.closed_at is None


# --------------------------------------------------------------------------
# 4: readonly callers cannot mutate
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_readonly_user_cannot_mutate_workflow(client_factory, seed, sync_session):
    client = client_factory(seed["readonly_a"], seed["tenant_a"], "readonly")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"lifecycle_state": "triaged"},
    )

    assert resp.status_code == 403
    alert = _alert_row(sync_session, seed["alert_plain"])
    assert alert.lifecycle_state == "new"


@pytest.mark.asyncio
async def test_readonly_user_cannot_assign(client_factory, seed, sync_session):
    client = client_factory(seed["readonly_a"], seed["tenant_a"], "readonly")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"assigned_to": str(seed["analyst_a"])},
    )

    assert resp.status_code == 403
    alert = _alert_row(sync_session, seed["alert_plain"])
    assert alert.assigned_to is None


# --------------------------------------------------------------------------
# 5-9: assignment semantics
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_valid_same_tenant_assignment_succeeds(client_factory, seed, sync_session):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"assigned_to": str(seed["lead_a"])},
    )

    assert resp.status_code == 200
    alert = _alert_row(sync_session, seed["alert_plain"])
    assert alert.assigned_to == seed["lead_a"]
    assert alert.assigned_at is not None


@pytest.mark.asyncio
async def test_reassignment_succeeds_and_restamps_assigned_at(
    client_factory, seed, sync_session
):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    before = _alert_row(sync_session, seed["alert_assigned"])
    assert before.assigned_to == seed["analyst_a"]
    # Copy the value: the ORM identity map returns the same object for the
    # same row, so the object attribute would change with the update.
    assigned_at_before = before.assigned_at

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_assigned']}",
        json={"assigned_to": str(seed["lead_a"])},
    )

    assert resp.status_code == 200
    after = _alert_row(sync_session, seed["alert_assigned"])
    assert after.assigned_to == seed["lead_a"]
    assert after.assigned_at is not None
    assert after.assigned_at != assigned_at_before


@pytest.mark.asyncio
async def test_explicit_unassignment_succeeds(client_factory, seed, sync_session):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_assigned']}",
        json={"assigned_to": None},
    )

    assert resp.status_code == 200
    alert = _alert_row(sync_session, seed["alert_assigned"])
    assert alert.assigned_to is None
    # Unassignment clears the assignment stamp: an unassigned alert has no
    # assignment time.
    assert alert.assigned_at is None


@pytest.mark.asyncio
async def test_omitted_assignment_is_left_unchanged(client_factory, seed, sync_session):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    before = _alert_row(sync_session, seed["alert_assigned"])
    assigned_at_before = before.assigned_at

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_assigned']}",
        json={"lifecycle_state": "triaged"},
    )

    assert resp.status_code == 200
    after = _alert_row(sync_session, seed["alert_assigned"])
    assert after.assigned_to == seed["analyst_a"]
    assert after.assigned_at == assigned_at_before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    ["cross_tenant", "inactive", "nonexistent"],
)
async def test_invalid_assignees_are_rejected_indistinguishably(
    client_factory, seed, sync_session, case
):
    """Foreign, inactive and unknown assignees must look identical.

    A different status code or message per case would turn the endpoint
    into an oracle for the existence of users in other tenants.
    """
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    if case == "cross_tenant":
        assignee = seed["analyst_b"]
    elif case == "inactive":
        assignee = seed["inactive_a"]
    else:
        assignee = uuid4()

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"assigned_to": str(assignee)},
    )

    assert resp.status_code == 404
    assert resp.json()["detail"] == "Assignee not found"
    alert = _alert_row(sync_session, seed["alert_plain"])
    assert alert.assigned_to is None
    assert _audit_rows(sync_session, seed["alert_plain"], seed["tenant_a"]) == []


# --------------------------------------------------------------------------
# 10-13: lifecycle and payload validation
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lifecycle_change_to_resolved_sets_closed_at(client_factory, seed, sync_session):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"lifecycle_state": "resolved"},
    )

    assert resp.status_code == 200
    alert = _alert_row(sync_session, seed["alert_plain"])
    assert alert.lifecycle_state == "resolved"
    assert alert.closed_at is not None


@pytest.mark.asyncio
async def test_reopening_clears_closed_at(client_factory, seed, sync_session):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_closed']}",
        json={"lifecycle_state": "investigating"},
    )

    assert resp.status_code == 200
    alert = _alert_row(sync_session, seed["alert_closed"])
    assert alert.lifecycle_state == "investigating"
    assert alert.closed_at is None


@pytest.mark.asyncio
async def test_false_positive_also_closes_the_alert(client_factory, seed, sync_session):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"lifecycle_state": "false_positive"},
    )

    assert resp.status_code == 200
    alert = _alert_row(sync_session, seed["alert_plain"])
    assert alert.lifecycle_state == "false_positive"
    assert alert.closed_at is not None


@pytest.mark.asyncio
async def test_invalid_lifecycle_is_rejected(client_factory, seed, sync_session):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"lifecycle_state": "nonsense"},
    )

    assert resp.status_code == 422
    alert = _alert_row(sync_session, seed["alert_plain"])
    assert alert.lifecycle_state == "new"
    assert _audit_rows(sync_session, seed["alert_plain"], seed["tenant_a"]) == []


@pytest.mark.asyncio
async def test_empty_patch_is_rejected(client_factory, seed, sync_session):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(f"/api/v1/alerts/{seed['alert_plain']}", json={})

    assert resp.status_code == 400
    alert = _alert_row(sync_session, seed["alert_plain"])
    assert alert.lifecycle_state == "new"
    assert _audit_rows(sync_session, seed["alert_plain"], seed["tenant_a"]) == []


@pytest.mark.asyncio
async def test_client_cannot_choose_actor_or_tenant(client_factory, seed, sync_session):
    """Audit identity is server-derived; the client cannot inject it."""
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={
            "lifecycle_state": "triaged",
            "actor_id": str(seed["analyst_b"]),
            "tenant_id": str(seed["tenant_b"]),
        },
    )

    assert resp.status_code == 422
    alert = _alert_row(sync_session, seed["alert_plain"])
    assert alert.lifecycle_state == "new"
    assert _audit_rows(sync_session, seed["alert_plain"], seed["tenant_a"]) == []


# --------------------------------------------------------------------------
# 14-17: audit events
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_noop_update_creates_no_audit_event(client_factory, seed, sync_session):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"lifecycle_state": "new"},
    )

    assert resp.status_code == 200
    assert _audit_rows(sync_session, seed["alert_plain"], seed["tenant_a"]) == []


@pytest.mark.asyncio
async def test_each_meaningful_mutation_records_its_action(
    client_factory, seed, sync_session
):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    # lifecycle
    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"lifecycle_state": "triaged"},
    )
    assert resp.status_code == 200

    # assignment
    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"assigned_to": str(seed["analyst_a"])},
    )
    assert resp.status_code == 200

    # reassignment
    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"assigned_to": str(seed["lead_a"])},
    )
    assert resp.status_code == 200

    # unassignment
    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"assigned_to": None},
    )
    assert resp.status_code == 200

    # notes
    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"analyst_notes": "confirmed malicious activity"},
    )
    assert resp.status_code == 200

    # tags
    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"tags": ["apt", "credential-access"]},
    )
    assert resp.status_code == 200

    actions = [
        row.action
        for row in _audit_rows(sync_session, seed["alert_plain"], seed["tenant_a"])
    ]
    assert actions == [
        "alert.lifecycle_changed",
        "alert.assigned",
        "alert.reassigned",
        "alert.unassigned",
        "alert.notes_changed",
        "alert.tags_changed",
    ]


@pytest.mark.asyncio
async def test_audit_identity_is_server_derived(client_factory, seed, sync_session):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"lifecycle_state": "triaged"},
    )
    assert resp.status_code == 200

    rows = _audit_rows(sync_session, seed["alert_plain"], seed["tenant_a"])
    assert len(rows) == 1
    row = rows[0]
    assert row.actor_id == seed["analyst_a"]
    assert row.tenant_id == seed["tenant_a"]
    assert row.resource_id == seed["alert_plain"]
    assert row.resource_type == "normalized_alert"
    assert row.created_at is not None


@pytest.mark.asyncio
async def test_audit_metadata_never_contains_note_contents(
    client_factory, seed, sync_session
):
    secret_note = "password hunter2 - rotate the domain admin credential"
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_notes']}",
        json={"analyst_notes": secret_note},
    )
    assert resp.status_code == 200

    rows = _audit_rows(sync_session, seed["alert_notes"], seed["tenant_a"])
    assert len(rows) == 1
    metadata = rows[0].metadata_ or {}
    assert "hunter2" not in str(metadata)
    assert secret_note not in str(metadata)
    # Only the size of the change is recorded.
    assert metadata.get("to_length") == len(secret_note)
    assert metadata.get("from_length") == len("initial note")


@pytest.mark.asyncio
async def test_audit_history_only_returns_the_requested_alert(client_factory, seed):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"lifecycle_state": "triaged"},
    )
    assert resp.status_code == 200

    resp = await client.get(f"/api/v1/alerts/{seed['alert_plain']}/audit")

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert len(body["items"]) == 1
    event = body["items"][0]
    assert event["action"] == "alert.lifecycle_changed"
    assert event["resource_type"] == "normalized_alert"
    assert event["resource_id"] == str(seed["alert_plain"])
    assert event["metadata"] == {"from": "new", "to": "triaged"}


@pytest.mark.asyncio
async def test_cross_tenant_audit_access_is_denied(client_factory, seed):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.get(f"/api/v1/alerts/{seed['alert_foreign']}/audit")

    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_audit_read_sanitises_legacy_metadata(client_factory, seed):
    """Stored metadata is projected through the sanitiser on read as well.

    The write path already drops unsafe keys, but a row written by an
    older writer (or by any other code path) is read straight from the
    database. The response must therefore be sanitised again on the way
    out, so a legacy row cannot disclose a note body, an API key or a raw
    payload.
    """
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.get(f"/api/v1/alerts/{seed['alert_other']}/audit")

    assert resp.status_code == 200
    body = resp.json()
    serialized = str(body)
    assert "legacy secret note body" not in serialized
    assert "sk-live-legacy-key" not in serialized
    assert "raw_payload" not in serialized

    legacy = [
        event for event in body["items"] if event["action"] == "alert.notes_changed"
    ]
    assert len(legacy) == 1
    metadata = legacy[0]["metadata"]
    # The harmless part of the metadata survives ...
    assert metadata.get("to_length") == 12
    # ... and the unsafe keys are gone.
    assert "note" not in metadata
    assert "api_key" not in metadata
    assert "raw_payload" not in metadata


@pytest.mark.asyncio
async def test_workflow_audit_metadata_is_not_damaged_by_the_read_sanitiser(
    client_factory, seed
):
    """The read-side projection must not drop legitimate workflow metadata."""
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_plain']}",
        json={"lifecycle_state": "triaged", "tags": ["apt"]},
    )
    assert resp.status_code == 200

    resp = await client.get(f"/api/v1/alerts/{seed['alert_plain']}/audit")
    assert resp.status_code == 200
    items = resp.json()["items"]
    metadata = {event["action"]: event["metadata"] for event in items}
    assert metadata["alert.lifecycle_changed"] == {"from": "new", "to": "triaged"}
    assert metadata["alert.tags_changed"] == {"from_count": 0, "to_count": 1}


@pytest.mark.asyncio
async def test_audit_pagination_and_ordering_are_deterministic(client_factory, seed):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    # Five lifecycle changes produce five ordered events.
    for state in ("triaged", "investigating", "contained", "resolved", "new"):
        resp = await client.patch(
            f"/api/v1/alerts/{seed['alert_plain']}",
            json={"lifecycle_state": state},
        )
        assert resp.status_code == 200

    resp = await client.get(
        f"/api/v1/alerts/{seed['alert_plain']}/audit",
        params={"page_size": 2},
    )
    assert resp.status_code == 200
    first = resp.json()
    assert first["total"] == 5
    assert len(first["items"]) == 2

    resp = await client.get(
        f"/api/v1/alerts/{seed['alert_plain']}/audit",
        params={"page_size": 2, "page": 2},
    )
    second = resp.json()
    resp = await client.get(
        f"/api/v1/alerts/{seed['alert_plain']}/audit",
        params={"page_size": 2, "page": 3},
    )
    third = resp.json()

    collected = first["items"] + second["items"] + third["items"]
    assert len(collected) == 5
    ids = [event["id"] for event in collected]
    assert ids == sorted(ids), "audit events are not in chronological order"
    timestamps = [event["created_at"] for event in collected]
    assert timestamps == sorted(timestamps)
    states = [event["metadata"].get("to") for event in collected]
    assert states == ["triaged", "investigating", "contained", "resolved", "new"]

    # Repeating the same request returns exactly the same page.
    repeat = await client.get(
        f"/api/v1/alerts/{seed['alert_plain']}/audit",
        params={"page_size": 2},
    )
    assert [event["id"] for event in repeat.json()["items"]] == ids[:2]


@pytest.mark.asyncio
async def test_failed_audit_write_rolls_back_the_mutation(
    client_factory, seed, sync_session, monkeypatch
):
    """A mutation without its audit record must not survive."""
    from app.services import audit as audit_module

    async def _boom(*args, **kwargs):
        raise RuntimeError("audit sink unavailable")

    monkeypatch.setattr(audit_module, "record_audit_event", _boom)

    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    with pytest.raises(RuntimeError):
        await client.patch(
            f"/api/v1/alerts/{seed['alert_plain']}",
            json={"lifecycle_state": "triaged"},
        )

    alert = _alert_row(sync_session, seed["alert_plain"])
    assert alert.lifecycle_state == "new", "the mutation survived a failed audit write"
    assert alert.closed_at is None
    assert _audit_rows(sync_session, seed["alert_plain"], seed["tenant_a"]) == []


# --------------------------------------------------------------------------
# assignee selector
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_assignee_endpoint_is_tenant_scoped_and_minimal(client_factory, seed):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.get("/api/v1/alerts/assignees")

    assert resp.status_code == 200
    body = resp.json()
    ids = {item["id"] for item in body["items"]}
    assert str(seed["analyst_a"]) in ids
    assert str(seed["lead_a"]) in ids
    assert str(seed["inactive_a"]) not in ids, "a deactivated user must not be offered"
    assert str(seed["analyst_b"]) not in ids, "another tenant's user leaked"
    for item in body["items"]:
        assert set(item.keys()) == {"id", "email", "role"}
        assert "hashed_password" not in item


@pytest.mark.asyncio
async def test_assignee_endpoint_is_not_shadowed_by_the_alert_route(client_factory, seed):
    """`/alerts/assignees` must not be parsed as an alert id."""
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")

    resp = await client.get("/api/v1/alerts/assignees")

    assert resp.status_code == 200
    assert "items" in resp.json()


@pytest.mark.asyncio
async def test_assignee_endpoint_is_readable_for_readonly_users(client_factory, seed):
    client = client_factory(seed["readonly_a"], seed["tenant_a"], "readonly")

    resp = await client.get("/api/v1/alerts/assignees")

    assert resp.status_code == 200
