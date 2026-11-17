"""P0 security regression suite -- database-backed, two tenants.

Covers the four fixes in the P0 security package against a real PostgreSQL:

* public registration can only ever produce ``analyst`` (schema rejection +
  persisted role);
* ``GET /api/v1/alerts/{id}`` never attaches a raw event belonging to another
  tenant;
* ``PATCH /api/v1/alerts/{id}`` accepts only an existing, active user of the
  caller's own tenant, and answers 404 instead of leaking an IntegrityError as
  a 500;
* ``POST /api/v1/auth/refresh`` refuses deactivated users;
* ``readonly`` callers can read their own tenant's alerts and cases but cannot
  mutate anything.

Requires a disposable PostgreSQL:

* ``TEST_DATABASE_URL``        -- ``postgresql://...`` (sync, psycopg2), used
  for seeding and for post-request assertions.
* ``TEST_DATABASE_URL_ASYNC``  -- optional ``postgresql+asyncpg://...`` for the
  same database; derived from ``TEST_DATABASE_URL`` when absent so CI only has
  to supply one variable.

The schema is created straight from the ORM metadata so this suite is
self-contained and does not depend on the alembic chain being replayable in the
target database.

Skipped when ``TEST_DATABASE_URL`` is absent -- but never silently in CI: the
"P0 security tenant-isolation tests" step in .github/workflows/ci.yml supplies
the variable and fails the build if this module is skipped rather than run.
"""

import os
import sys
from datetime import UTC, datetime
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


# --------------------------------------------------------------------------
# environment helpers
# --------------------------------------------------------------------------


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


@pytest.fixture(scope="module")
def seed(schema):
    """Two tenants, each with users and a raw event; tenant A owns the alerts."""
    from sqlalchemy.orm import sessionmaker

    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.raw_event import RawEvent
    from app.db.models.tenant import Tenant
    from app.db.models.user import User

    Session = sessionmaker(bind=schema, expire_on_commit=False)
    now = datetime.now(UTC)

    tenant_a, tenant_b = uuid4(), uuid4()
    analyst_a = uuid4()          # tenant A, active, analyst
    readonly_a = uuid4()         # tenant A, active, readonly
    inactive_a = uuid4()         # tenant A, deactivated
    analyst_b = uuid4()          # tenant B, active (cross-tenant reference)
    raw_a, raw_b = uuid4(), uuid4()
    alert_same = uuid4()         # tenant A alert -> tenant A raw event
    alert_cross = uuid4()        # tenant A alert -> tenant B raw event
    alert_readonly = uuid4()     # tenant A alert used by role tests

    # One dedicated alert per assignment test. Sharing a single row made the
    # outcomes order-dependent: the "success" case commits an assignee, so a
    # rejection case reusing that row could observe state another test wrote.
    alert_assign_unknown = uuid4()    # unknown assignee id
    alert_assign_cross = uuid4()      # cross-tenant assignee
    alert_assign_inactive = uuid4()   # deactivated assignee
    alert_assign_ok = uuid4()         # valid same-tenant assignee
    alert_assigned = uuid4()          # seeded WITH an assignee already

    with Session() as s:
        s.add(Tenant(id=tenant_a, name=f"p0-a-{uuid4().hex[:8]}"))
        s.add(Tenant(id=tenant_b, name=f"p0-b-{uuid4().hex[:8]}"))
        s.flush()

        s.add(
            User(
                id=analyst_a,
                tenant_id=tenant_a,
                email=f"analyst-a-{uuid4().hex[:8]}@example.com",
                hashed_password="x" * 20,
                role="analyst",
                is_active=True,
            )
        )
        s.add(
            User(
                id=readonly_a,
                tenant_id=tenant_a,
                email=f"readonly-a-{uuid4().hex[:8]}@example.com",
                hashed_password="x" * 20,
                role="readonly",
                is_active=True,
            )
        )
        s.add(
            User(
                id=inactive_a,
                tenant_id=tenant_a,
                email=f"inactive-a-{uuid4().hex[:8]}@example.com",
                hashed_password="x" * 20,
                role="analyst",
                is_active=False,
            )
        )
        s.add(
            User(
                id=analyst_b,
                tenant_id=tenant_b,
                email=f"analyst-b-{uuid4().hex[:8]}@example.com",
                hashed_password="x" * 20,
                role="analyst",
                is_active=True,
            )
        )
        s.flush()

        s.add(
            RawEvent(
                id=raw_a,
                tenant_id=tenant_a,
                correlation_id="p0-a",
                payload={"secret": "TENANT_A_RAW_PAYLOAD"},
            )
        )
        s.add(
            RawEvent(
                id=raw_b,
                tenant_id=tenant_b,
                correlation_id="p0-b",
                payload={"secret": "TENANT_B_RAW_PAYLOAD"},
            )
        )
        s.flush()

        def _alert(alert_id, raw_event_id, title):
            return NormalizedAlert(
                id=alert_id,
                tenant_id=tenant_a,
                raw_event_id=raw_event_id,
                fingerprint=uuid4().hex[:64],
                time_bucket="p0-bucket",
                title=title,
                severity="high",
                status="NORMALIZED",
                detected_at=now,
                normalized_payload={},
                lifecycle_state="new",
                tags=[],
            )

        s.add(_alert(alert_same, raw_a, "A alert with own raw event"))
        # Deliberate mis-association: the precondition the tenant predicate
        # defends against. A single-column FK permits it.
        s.add(_alert(alert_cross, raw_b, "A alert pointing at B raw event"))
        s.add(_alert(alert_readonly, None, "A alert for role tests"))
        s.add(_alert(alert_assign_unknown, None, "A alert: unknown assignee"))
        s.add(_alert(alert_assign_cross, None, "A alert: cross-tenant assignee"))
        s.add(_alert(alert_assign_inactive, None, "A alert: inactive assignee"))
        s.add(_alert(alert_assign_ok, None, "A alert: valid assignee"))
        # Seeded with an assignee and a known assigned_at so the
        # "unrelated patch must not disturb the assignment" test is
        # self-contained and does not depend on another test running first.
        preassigned = _alert(alert_assigned, None, "A alert already assigned")
        preassigned.assigned_to = analyst_a
        preassigned.assigned_at = now
        s.add(preassigned)
        s.commit()

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "analyst_a": analyst_a,
        "readonly_a": readonly_a,
        "inactive_a": inactive_a,
        "analyst_b": analyst_b,
        "raw_a": raw_a,
        "raw_b": raw_b,
        "alert_same": alert_same,
        "alert_cross": alert_cross,
        "alert_readonly": alert_readonly,
        "alert_assign_unknown": alert_assign_unknown,
        "alert_assign_cross": alert_assign_cross,
        "alert_assign_inactive": alert_assign_inactive,
        "alert_assign_ok": alert_assign_ok,
        "alert_assigned": alert_assigned,
        "payload_b": "TENANT_B_RAW_PAYLOAD",
    }


@pytest.fixture
async def client_factory(seed):
    """Build an AsyncClient whose identity and DB session are bound to the
    disposable database. Only the authenticated-user dependency is overridden;
    every tenant predicate in the routes is exercised for real."""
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
            # Mirrors app.db.session.get_db: commit on success, roll back if
            # the endpoint raised, so assertions see the same durable state
            # production would leave behind.
            async with SessionLocal() as session:
                yield session
                await session.commit()

        async def override_user():
            # A real ORM User so the production contract (attributes id,
            # tenant_id, role, is_active) holds.
            return User(
                id=user_id,
                tenant_id=tenant_id,
                email="p0@example.com",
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

    for c in clients:
        await c.aclose()
    app.dependency_overrides.clear()
    await engine.dispose()


@pytest.fixture
def sync_session(schema):
    from sqlalchemy.orm import sessionmaker

    Session = sessionmaker(bind=schema, expire_on_commit=False)
    with Session() as s:
        yield s


# --------------------------------------------------------------------------
# 1. public registration
# --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["admin", "lead", "readonly", "superuser"])
async def test_public_registration_rejects_privileged_roles(
    client_factory, seed, sync_session, role
):
    from app.db.models.tenant import Tenant
    from app.db.models.user import User

    client = client_factory(uuid4(), uuid4(), "analyst")
    email = f"p0-{uuid4().hex[:8]}@example.com"
    tenant_name = f"p0-tenant-{uuid4().hex[:8]}"
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "Password123!",
            "tenant_name": tenant_name,
            "role": role,
        },
    )
    # Rejected at schema validation: the request never reaches the handler.
    assert resp.status_code == 422

    # Rejection must not have half-created the tenant or the user either.
    assert (
        sync_session.query(User).filter(User.email == email).count() == 0
    ), "a user row was persisted for a rejected registration role"
    assert (
        sync_session.query(Tenant).filter(Tenant.name == tenant_name).count() == 0
    ), "a tenant row was persisted for a rejected registration role"


@pytest.mark.asyncio
async def test_public_registration_persists_analyst_for_explicit_analyst(
    client_factory, seed, sync_session
):
    from app.db.models.user import User

    client = client_factory(uuid4(), uuid4(), "analyst")
    email = f"p0-{uuid4().hex[:8]}@example.com"
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "Password123!",
            "tenant_name": f"p0-tenant-{uuid4().hex[:8]}",
            "role": "analyst",
        },
    )
    assert resp.status_code == 201
    assert resp.json().get("access_token")

    persisted = sync_session.query(User).filter(User.email == email).one()
    assert persisted.role == "analyst"


@pytest.mark.asyncio
async def test_public_registration_defaults_to_analyst(client_factory, sync_session):
    """Omitting `role` entirely must not fall back to a privileged default."""
    from app.db.models.user import User

    client = client_factory(uuid4(), uuid4(), "analyst")
    email = f"p0-{uuid4().hex[:8]}@example.com"
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "Password123!",
            "tenant_name": f"p0-tenant-{uuid4().hex[:8]}",
        },
    )
    assert resp.status_code == 201
    persisted = sync_session.query(User).filter(User.email == email).one()
    assert persisted.role == "analyst"


@pytest.mark.asyncio
async def test_registration_token_carries_analyst_role(client_factory):
    """The minted access token must not advertise a role we never granted."""
    from app.core.security import validate_access_token

    client = client_factory(uuid4(), uuid4(), "analyst")
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"p0-{uuid4().hex[:8]}@example.com",
            "password": "Password123!",
            "tenant_name": f"p0-tenant-{uuid4().hex[:8]}",
        },
    )
    assert resp.status_code == 201
    payload = validate_access_token(resp.json()["access_token"])
    assert payload["role"] == "analyst"


@pytest.mark.asyncio
async def test_registration_token_binds_subject_and_tenant_to_persisted_rows(
    client_factory, sync_session
):
    """The token must describe the account registration actually created.

    ``role == "analyst"`` would still pass if the token were minted for some
    other user or some other tenant. Binding ``sub`` and ``tenant_id`` to the
    persisted rows is what proves the token names the account that was just
    created -- so a future change that mints the token from a client-supplied
    tenant, or from a lookup that resolves to the wrong row, fails here.

    The token is decoded through the project's own validation function, the
    same one every authentication dependency uses, rather than a hand-rolled
    base64 decode that would keep passing if the signature check were dropped.
    Neither the password nor the token appears in any assertion message.
    """
    from app.core.security import validate_access_token
    from app.db.models.tenant import Tenant
    from app.db.models.user import User

    client = client_factory(uuid4(), uuid4(), "analyst")
    email = f"p0-{uuid4().hex[:8]}@example.com"
    tenant_name = f"p0-tenant-{uuid4().hex[:8]}"

    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Password123!", "tenant_name": tenant_name},
    )
    assert resp.status_code == 201

    payload = validate_access_token(resp.json()["access_token"])

    tenant = sync_session.query(Tenant).filter(Tenant.name == tenant_name).one()
    user = (
        sync_session.query(User)
        .filter(User.email == email, User.tenant_id == tenant.id)
        .one()
    )

    assert payload["role"] == "analyst"
    assert payload["type"] == "access"
    assert payload["sub"] == str(user.id), (
        "token subject must be the persisted new user id"
    )
    assert payload["tenant_id"] == str(tenant.id), (
        "token tenant must be the persisted new tenant id"
    )


# --------------------------------------------------------------------------
# 2. raw-event tenant boundary
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_alert_detail_returns_same_tenant_raw_payload(client_factory, seed):
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")
    resp = await client.get(f"/api/v1/alerts/{seed['alert_same']}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["raw_payload"] == {"secret": "TENANT_A_RAW_PAYLOAD"}


@pytest.mark.asyncio
async def test_alert_detail_hides_cross_tenant_raw_payload(client_factory, seed):
    """Positive and negative control for the ported tenant predicate.

    The alert legitimately belongs to tenant A and is returned; only the raw
    payload it points at belongs to tenant B and must not be disclosed.
    """
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")
    resp = await client.get(f"/api/v1/alerts/{seed['alert_cross']}")
    # Must not 500: a missing row is a normal outcome, not a server error.
    assert resp.status_code == 200
    body = resp.json()
    assert body["raw_payload"] is None
    assert seed["payload_b"] not in str(body)


# --------------------------------------------------------------------------
# 3. alert assignment
# --------------------------------------------------------------------------


def _assert_unassigned(sync_session, alert_id, why):
    """A rejected assignment must leave BOTH assignment fields untouched."""
    from app.db.models.normalized_alert import NormalizedAlert

    sync_session.expire_all()
    alert = sync_session.get(NormalizedAlert, alert_id)
    assert alert.assigned_to is None, f"{why}: assignee must not be persisted"
    assert alert.assigned_at is None, f"{why}: assigned_at must not be stamped"
    return alert


@pytest.mark.asyncio
async def test_assign_unknown_uuid_returns_404_not_500(client_factory, seed, sync_session):
    """An unknown id used to reach the database and surface as a 500.

    Own alert row, so nothing another test wrote can satisfy or mask the
    assertion either way.
    """
    alert_id = seed["alert_assign_unknown"]
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")
    resp = await client.patch(
        f"/api/v1/alerts/{alert_id}",
        json={"assigned_to": str(uuid4())},
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Assignee not found"
    _assert_unassigned(sync_session, alert_id, "unknown assignee id")


@pytest.mark.asyncio
async def test_assign_cross_tenant_user_returns_404(client_factory, seed, sync_session):
    """A user in another tenant is not a valid assignee.

    Own alert row: the rejection must stand on its own and must not observe
    an assignee written by the success case.
    """
    alert_id = seed["alert_assign_cross"]
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")
    resp = await client.patch(
        f"/api/v1/alerts/{alert_id}",
        json={"assigned_to": str(seed["analyst_b"])},
    )
    assert resp.status_code == 404
    _assert_unassigned(sync_session, alert_id, "cross-tenant assignee")


@pytest.mark.asyncio
async def test_assign_inactive_user_returns_404(client_factory, seed, sync_session):
    """A deactivated same-tenant user is not a valid assignee.

    Own alert row, independent of every other assignment case.
    """
    alert_id = seed["alert_assign_inactive"]
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")
    resp = await client.patch(
        f"/api/v1/alerts/{alert_id}",
        json={"assigned_to": str(seed["inactive_a"])},
    )
    assert resp.status_code == 404
    _assert_unassigned(sync_session, alert_id, "deactivated assignee")


@pytest.mark.asyncio
async def test_assign_active_same_tenant_user_succeeds_and_sets_assigned_at(
    client_factory, seed, sync_session
):
    """The positive control: a valid assignee is persisted and stamped.

    Own alert row, so committing here cannot influence the rejection cases.
    """
    from app.db.models.normalized_alert import NormalizedAlert

    alert_id = seed["alert_assign_ok"]
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")
    resp = await client.patch(
        f"/api/v1/alerts/{alert_id}",
        json={"assigned_to": str(seed["analyst_a"])},
    )
    assert resp.status_code == 200
    sync_session.expire_all()
    alert = sync_session.get(NormalizedAlert, alert_id)
    assert alert.assigned_to == seed["analyst_a"]
    # assigned-at semantics preserved: stamped exactly when an assignee is set.
    assert alert.assigned_at is not None


@pytest.mark.asyncio
async def test_patch_without_assignee_leaves_assignment_untouched(
    client_factory, seed, sync_session
):
    """Updating unrelated workflow fields must not clear or restamp the assignee.

    Self-contained: the alert is seeded with an assignee and a known
    ``assigned_at``, so this holds when the test is selected on its own and is
    not conditioned on another test having assigned it first.
    """
    from app.db.models.normalized_alert import NormalizedAlert

    alert_id = seed["alert_assigned"]
    sync_session.expire_all()
    before = sync_session.get(NormalizedAlert, alert_id)
    assert before.assigned_to == seed["analyst_a"]
    assigned_at_before = before.assigned_at

    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")
    resp = await client.patch(
        f"/api/v1/alerts/{alert_id}",
        json={"lifecycle_state": "investigating", "analyst_notes": "note"},
    )
    assert resp.status_code == 200

    sync_session.expire_all()
    after = sync_session.get(NormalizedAlert, alert_id)
    assert after.analyst_notes == "note"
    assert after.assigned_to == seed["analyst_a"], "unrelated patch must not clear assignee"
    assert after.assigned_at == assigned_at_before, "unrelated patch must not restamp assigned_at"


# --------------------------------------------------------------------------
# 4. refresh and inactive users
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_refresh_for_active_user_returns_access_token(client_factory, seed):
    from app.core.security import create_refresh_token

    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")
    client.cookies.set("soc_refresh_token", create_refresh_token(subject=seed["analyst_a"]))
    resp = await client.post("/api/v1/auth/refresh")
    assert resp.status_code == 200
    assert resp.json().get("access_token")


@pytest.mark.asyncio
async def test_refresh_for_inactive_user_is_rejected(client_factory, seed):
    """A refresh cookie issued before deactivation must stop working."""
    from app.core.security import create_refresh_token

    client = client_factory(seed["inactive_a"], seed["tenant_a"], "analyst")
    client.cookies.set("soc_refresh_token", create_refresh_token(subject=seed["inactive_a"]))
    resp = await client.post("/api/v1/auth/refresh")
    assert resp.status_code == 401
    assert resp.json().get("access_token") is None


# --------------------------------------------------------------------------
# 5. role-based access at real endpoints
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_readonly_can_read_own_tenant_alerts(client_factory, seed):
    client = client_factory(seed["readonly_a"], seed["tenant_a"], "readonly")
    listed = await client.get("/api/v1/alerts")
    assert listed.status_code == 200
    assert listed.json()["total"] >= 1

    detail = await client.get(f"/api/v1/alerts/{seed['alert_readonly']}")
    assert detail.status_code == 200


@pytest.mark.asyncio
async def test_readonly_can_read_own_tenant_cases(client_factory, seed):
    client = client_factory(seed["readonly_a"], seed["tenant_a"], "readonly")
    resp = await client.get("/api/v1/cases")
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_readonly_cannot_patch_alert(client_factory, seed):
    client = client_factory(seed["readonly_a"], seed["tenant_a"], "readonly")
    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_readonly']}",
        json={"lifecycle_state": "resolved", "analyst_notes": "readonly was here"},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_readonly_cannot_assign_alert(client_factory, seed):
    client = client_factory(seed["readonly_a"], seed["tenant_a"], "readonly")
    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_readonly']}",
        json={"assigned_to": str(seed["analyst_a"])},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_readonly_cannot_create_case(client_factory, seed):
    client = client_factory(seed["readonly_a"], seed["tenant_a"], "readonly")
    resp = await client.post(
        "/api/v1/cases",
        json={"title": "readonly case", "severity": "high"},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_readonly_cannot_update_case(client_factory, seed):
    client = client_factory(seed["readonly_a"], seed["tenant_a"], "readonly")
    resp = await client.patch(f"/api/v1/cases/{uuid4()}", json={"title": "x"})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_readonly_cannot_ingest_event(client_factory, seed):
    client = client_factory(seed["readonly_a"], seed["tenant_a"], "readonly")
    resp = await client.post("/api/v1/ingest/event", json={"source": "webhook", "payload": {}})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_readonly_cannot_replay_raw_event(client_factory, seed):
    client = client_factory(seed["readonly_a"], seed["tenant_a"], "readonly")
    resp = await client.post(f"/api/v1/replay/{seed['raw_a']}")
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_analyst_retains_write_access(client_factory, seed):
    """The gate must not over-block ordinary write roles."""
    client = client_factory(seed["analyst_a"], seed["tenant_a"], "analyst")
    resp = await client.patch(
        f"/api/v1/alerts/{seed['alert_readonly']}",
        json={"lifecycle_state": "investigating"},
    )
    assert resp.status_code == 200
    assert resp.json()["lifecycle_state"] == "investigating"
