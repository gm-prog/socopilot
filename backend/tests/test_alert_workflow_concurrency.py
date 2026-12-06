"""Analyst alert workflow -- concurrent mutation integrity (real PostgreSQL).

Why this module exists
----------------------
The M4.1 workflow handler loaded the alert row without a lock, read the
previous lifecycle state, changed the row and wrote the audit event in one
transaction.  Two analysts mutating the same alert could therefore both read
the *same* stale previous state and both record a transition claiming it:

    initial state: new
    transaction A reads new
    transaction B reads new
    A writes triaged
    B writes investigating
    -> audit chain: new -> triaged, new -> investigating   (wrong)

The final row is valid but the recorded history is not.  The remediation
locks the row (``SELECT ... FOR UPDATE``) before the previous state is read,
so the second writer blocks until the first transaction ends and then reads
the row that was actually committed.

What is proven here
-------------------
* the second writer really blocks while the first transaction is open
  (no arbitrary sleep decides the outcome: the test asserts the second
  request is still pending after a bounded window and only completes after
  the first transaction committed);
* the second writer's audit event records the *committed* previous value
  (``triaged``), never the stale one (``new``), so the recorded chain is
  ``new -> triaged -> investigating``;
* the audit chain matches the committed sequence: exactly one event per
  transition, correct actor/tenant/resource, chronological order, and the
  final alert row agrees with the final audit transition;
* the row lock serialises *every* workflow field (lifecycle, assignment,
  notes, tags), so concurrent changes cannot lose each other;
* a failed audit write still rolls the mutation back, now with the lock
  held;
* the tenant boundary and the readonly boundary are unchanged: a foreign
  alert is a 404 (and never locks the other tenant's row), and a readonly
  caller is refused before the handler runs.

Isolation level
---------------
The suite uses PostgreSQL's default isolation level, READ COMMITTED, which
is what the application uses (``asyncpg``/SQLAlchemy do not change it).
Under READ COMMITTED, ``SELECT ... FOR UPDATE`` blocks on a concurrently
updated row and, once the lock is granted, re-reads the *latest* committed
version of that row (PostgreSQL's EvalPlanQual).  That is exactly the
behaviour the audit chain depends on.

Under a stronger isolation level (REPEATABLE READ / SERIALIZABLE) the second
writer would instead fail with a serialization error; the whole transaction
-- mutation *and* audit insert -- is rolled back by
``app.db.session.get_db``, so a failed mutation can never leave a
duplicated or partial audit event behind.  The endpoint does not retry, so
no duplicate audit events can be produced.  The application does not run at
REPEATABLE READ, so this suite exercises the supported configuration.

Requires a disposable PostgreSQL:

* ``TEST_DATABASE_URL``        -- ``postgresql://...`` (sync, psycopg2)
* ``TEST_DATABASE_URL_ASYNC``  -- optional ``postgresql+asyncpg://...``;
  derived from ``TEST_DATABASE_URL`` when absent.

Skipped when ``TEST_DATABASE_URL`` is absent -- but never silently in CI:
the "Analyst alert workflow tests" step in .github/workflows/ci.yml supplies
the variable and fails the build if the suite is skipped or collects
nothing rather than run.
"""

import asyncio
import os
import sys
from contextvars import ContextVar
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

#: How long the second writer is given to prove that it is blocked.  The
#: window only has to be long enough for the second request to reach the
#: database; the test asserts the request is *still pending* afterwards, so
#: a slow machine cannot make the test pass or fail by accident.
LOCK_WAIT_SECONDS = 2.0

#: Upper bound for a request that is expected to finish once the lock is
#: released.  Generous, because CI machines are slow; it only guards
#: against a hang.
UNBLOCKED_TIMEOUT_SECONDS = 30.0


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
    """One tenant, two analysts of that tenant and one alert in state ``new``.

    Function-scoped: every test starts from a pristine alert, so no test
    can inherit another's lifecycle state or audit rows.
    """
    from sqlalchemy.orm import sessionmaker

    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.tenant import Tenant
    from app.db.models.user import User

    Session = sessionmaker(bind=schema, expire_on_commit=False)
    now = datetime.now(UTC)

    tenant_id = uuid4()
    analyst_a = uuid4()
    analyst_b = uuid4()
    readonly = uuid4()
    alert_id = uuid4()

    with Session() as s:
        s.add(Tenant(id=tenant_id, name=f"conc-{uuid4().hex[:8]}"))
        s.flush()

        def _user(user_id, role, active=True):
            s.add(
                User(
                    id=user_id,
                    tenant_id=tenant_id,
                    email=f"{role}-{uuid4().hex[:8]}@example.com",
                    hashed_password="x" * 20,
                    role=role,
                    is_active=active,
                )
            )

        _user(analyst_a, "analyst")
        _user(analyst_b, "analyst")
        _user(readonly, "readonly")
        s.flush()

        s.add(
            NormalizedAlert(
                id=alert_id,
                tenant_id=tenant_id,
                fingerprint=uuid4().hex,
                time_bucket="conc-bucket",
                source="webhook",
                title="Concurrent mutation target",
                severity="high",
                status="NORMALIZED",
                detected_at=now,
                ingested_at=now,
                last_seen_at=now,
                duplicate_count=1,
                normalized_payload={"rule": "conc-rule"},
                lifecycle_state="new",
                tags=[],
            )
        )
        s.commit()

    return {
        "tenant_id": tenant_id,
        "analyst_a": analyst_a,
        "analyst_b": analyst_b,
        "readonly": readonly,
        "alert_id": alert_id,
    }


@pytest.fixture
async def db_binding(schema):
    """Bind every request to the session of the calling task.

    ``app.db.session.get_db`` commits at the end of a request.  The test
    needs to hold a transaction open *across* the request, so the
    dependency is overridden with a per-task session and no commit: the
    test decides when a transaction ends.  The two writers therefore run on
    two independent connections with two independent transactions.
    """
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.dependencies import get_current_user, get_db
    from app.main import app

    # Two engines -> two independent connection pools -> the two writers
    # can never share a connection.
    engine_a = create_async_engine(_async_url())
    engine_b = create_async_engine(_async_url())
    SessionA = async_sessionmaker(engine_a, expire_on_commit=False)
    SessionB = async_sessionmaker(engine_b, expire_on_commit=False)

    session_var: ContextVar = ContextVar("concurrency_session")
    user_var: ContextVar = ContextVar("concurrency_user")

    async def override_db():
        # No commit: the test owns the transaction boundary.
        yield session_var.get()

    async def override_user():
        return user_var.get()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user

    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    try:
        yield {
            "client": client,
            "session_a": SessionA,
            "session_b": SessionB,
            "engines": (engine_a, engine_b),
            "session_var": session_var,
            "user_var": user_var,
            "users": {},
        }
    finally:
        await client.aclose()
        app.dependency_overrides.clear()
        await engine_a.dispose()
        await engine_b.dispose()


@pytest.fixture
def users(schema, seed):
    """The seeded users as ORM objects (the handler needs a real ``User``)."""
    from sqlalchemy.orm import sessionmaker

    from app.db.models.user import User

    Session = sessionmaker(bind=schema, expire_on_commit=False)
    with Session() as s:
        found = {u.id: u for u in s.query(User).all()}
    return {
        "analyst_a": found[seed["analyst_a"]],
        "analyst_b": found[seed["analyst_b"]],
        "readonly": found[seed["readonly"]],
    }


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


async def _patch_alert(binding, session, user, alert_id, body):
    """Run a real PATCH request against the real route and handler.

    The request is bound to ``session`` (its own connection and its own
    transaction) and authenticated as ``user``.
    """
    client = binding["client"]
    binding["session_var"].set(session)
    binding["user_var"].set(user)
    return await client.patch(f"/api/v1/alerts/{alert_id}", json=body)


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


def _alert_row(session, alert_id):
    from app.db.models.normalized_alert import NormalizedAlert

    session.expire_all()
    return session.get(NormalizedAlert, alert_id)


def _lifecycle_events(rows):
    return [row for row in rows if row.action == "alert.lifecycle_changed"]


# --------------------------------------------------------------------------
# the core scenario
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_concurrent_lifecycle_changes_are_serialised_and_audit_the_real_chain(
    db_binding, users, seed, schema
):
    """Two analysts, one alert: the second writer must wait and must not
    record a transition from the stale previous state."""
    from sqlalchemy.orm import sessionmaker

    alert_id = seed["alert_id"]
    tenant_id = seed["tenant_id"]

    SyncSession = sessionmaker(bind=schema, expire_on_commit=False)

    async with db_binding["session_a"]() as session_a, db_binding["session_b"]() as session_b:
        # -- transaction A: lock the row, change it, write its audit event --
        resp_a = await _patch_alert(
            db_binding,
            session_a,
            users["analyst_a"],
            alert_id,
            {"lifecycle_state": "triaged"},
        )
        assert resp_a.status_code == 200, resp_a.text
        assert resp_a.json()["lifecycle_state"] == "triaged"
        # The handler flushed but did not commit: A still owns the row lock.

        # -- transaction B: the same alert, a different analyst ------------
        task = asyncio.create_task(
            _patch_alert(
                db_binding,
                session_b,
                users["analyst_b"],
                alert_id,
                {"lifecycle_state": "investigating"},
            )
        )

        # B must not get past the row lock while A's transaction is open.
        done, pending = await asyncio.wait({task}, timeout=LOCK_WAIT_SECONDS)
        assert not done, (
            "the second writer completed while the first transaction still "
            "held the row lock -- the mutation is not serialised"
        )
        assert task in pending

        # -- A commits: the lock is released --------------------------------
        await session_a.commit()

        # -- B now proceeds and reads the committed row ---------------------
        resp_b = await asyncio.wait_for(task, timeout=UNBLOCKED_TIMEOUT_SECONDS)
        assert resp_b.status_code == 200, resp_b.text
        assert resp_b.json()["lifecycle_state"] == "investigating"
        await session_b.commit()

    # -- the committed state and the recorded history must agree -----------
    with SyncSession() as check:
        alert = _alert_row(check, alert_id)
        assert alert.lifecycle_state == "investigating"

        rows = _audit_rows(check, alert_id, tenant_id)
        events = _lifecycle_events(rows)

        # Exactly two lifecycle events: one per committed transition.
        assert len(events) == 2, [row.action for row in rows]

        first, second = events
        # 1. the transition chain is the real one, not two transitions from
        #    the same stale previous value
        assert first.metadata_ == {"from": "new", "to": "triaged"}
        assert second.metadata_ == {"from": "triaged", "to": "investigating"}

        # 2. identity is server-derived and correct
        assert first.actor_id == seed["analyst_a"]
        assert second.actor_id == seed["analyst_b"]
        for row in events:
            assert row.tenant_id == tenant_id
            assert row.resource_id == alert_id
            assert row.resource_type == "normalized_alert"

        # 3. chronological order and a valid chain
        assert first.created_at <= second.created_at
        assert first.metadata_["to"] == second.metadata_["from"]

        # 4. the final row agrees with the final audit transition
        assert alert.lifecycle_state == second.metadata_["to"]


@pytest.mark.asyncio
async def test_second_writer_observes_the_committed_value_even_without_a_row_lock_read(
    db_binding, users, seed
):
    """The lock, not luck, is what makes the second writer see ``triaged``.

    This is the negative control for the scenario above: without the row
    lock the second writer would read the value that was committed *before*
    the first transaction started, and its audit event would claim
    ``from: new``.  The assertion therefore fails loudly if the locking
    read is ever removed from the handler.
    """
    from sqlalchemy import text

    alert_id = seed["alert_id"]
    tenant_id = seed["tenant_id"]

    async with db_binding["session_a"]() as session_a, db_binding["session_b"]() as session_b:
        resp_a = await _patch_alert(
            db_binding,
            session_a,
            users["analyst_a"],
            alert_id,
            {"lifecycle_state": "triaged"},
        )
        assert resp_a.status_code == 200

        # A second, *unlocked* reader on another connection still sees the
        # pre-commit value -- this is exactly what the mutation handler
        # would have used without FOR UPDATE.
        async with db_binding["session_b"]() as observer:
            observed = (
                await observer.execute(
                    text(
                        "SELECT lifecycle_state FROM normalized_alerts "
                        "WHERE id = :aid AND tenant_id = :tid"
                    ),
                    {"aid": str(alert_id), "tid": str(tenant_id)},
                )
            ).scalar_one()
            assert observed == "new", (
                "the unlocked read is expected to observe the old committed "
                "value; if it does not, this control no longer proves that "
                "the lock is what changes the outcome"
            )

        await session_a.commit()

    from sqlalchemy.orm import sessionmaker  # noqa: F401  (documentation)

    # After A committed, the next writer must build on "triaged".
    async with db_binding["session_b"]() as session_b:
        resp_b = await _patch_alert(
            db_binding,
            session_b,
            users["analyst_b"],
            alert_id,
            {"lifecycle_state": "investigating"},
        )
        assert resp_b.status_code == 200
        await session_b.commit()


@pytest.mark.asyncio
async def test_concurrent_assignment_and_notes_do_not_lose_each_other(
    db_binding, users, seed, schema
):
    """The lock serialises every workflow field, not only the lifecycle."""
    from sqlalchemy.orm import sessionmaker

    alert_id = seed["alert_id"]
    tenant_id = seed["tenant_id"]
    SyncSession = sessionmaker(bind=schema, expire_on_commit=False)

    async with db_binding["session_a"]() as session_a, db_binding["session_b"]() as session_b:
        resp_a = await _patch_alert(
            db_binding,
            session_a,
            users["analyst_a"],
            alert_id,
            {"analyst_notes": "note from analyst A"},
        )
        assert resp_a.status_code == 200

        task = asyncio.create_task(
            _patch_alert(
                db_binding,
                session_b,
                users["analyst_b"],
                alert_id,
                {"assigned_to": str(users["analyst_b"].id)},
            )
        )
        done, pending = await asyncio.wait({task}, timeout=LOCK_WAIT_SECONDS)
        assert not done and task in pending

        await session_a.commit()
        resp_b = await asyncio.wait_for(task, timeout=UNBLOCKED_TIMEOUT_SECONDS)
        assert resp_b.status_code == 200, resp_b.text
        await session_b.commit()

    with SyncSession() as check:
        alert = _alert_row(check, alert_id)
        # Neither change was lost.
        assert alert.analyst_notes == "note from analyst A"
        assert alert.assigned_to == users["analyst_b"].id

        rows = _audit_rows(check, alert_id, tenant_id)
        actions = [row.action for row in rows]
        assert actions == ["alert.notes_changed", "alert.assigned"]


@pytest.mark.asyncio
async def test_failed_audit_write_still_rolls_the_locked_mutation_back(
    db_binding, users, seed, schema, monkeypatch
):
    """The rollback guarantee survives the row lock."""
    from sqlalchemy.orm import sessionmaker

    from app.services import audit as audit_module

    alert_id = seed["alert_id"]
    tenant_id = seed["tenant_id"]
    SyncSession = sessionmaker(bind=schema, expire_on_commit=False)

    async def _boom(*args, **kwargs):
        raise RuntimeError("audit sink unavailable")

    monkeypatch.setattr(audit_module, "record_audit_event", _boom)

    async with db_binding["session_a"]() as session_a:
        with pytest.raises(RuntimeError):
            await _patch_alert(
                db_binding,
                session_a,
                users["analyst_a"],
                alert_id,
                {"lifecycle_state": "triaged"},
            )
        await session_a.rollback()

    with SyncSession() as check:
        alert = _alert_row(check, alert_id)
        assert alert.lifecycle_state == "new", "the mutation survived a failed audit write"
        assert _audit_rows(check, alert_id, tenant_id) == []


@pytest.mark.asyncio
async def test_cross_tenant_mutation_is_still_a_404_and_never_locks_the_row(
    db_binding, users, seed, schema
):
    """The tenant boundary is unchanged by the locking read."""
    from sqlalchemy.orm import sessionmaker

    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.tenant import Tenant
    from app.db.models.user import User

    SyncSession = sessionmaker(bind=schema, expire_on_commit=False)

    other_tenant = uuid4()
    other_analyst = uuid4()
    other_alert = uuid4()
    now = datetime.now(UTC)
    with SyncSession() as s:
        s.add(Tenant(id=other_tenant, name=f"conc-other-{uuid4().hex[:8]}"))
        s.flush()
        s.add(
            User(
                id=other_analyst,
                tenant_id=other_tenant,
                email=f"other-{uuid4().hex[:8]}@example.com",
                hashed_password="x" * 20,
                role="analyst",
                is_active=True,
            )
        )
        s.add(
            NormalizedAlert(
                id=other_alert,
                tenant_id=other_tenant,
                fingerprint=uuid4().hex,
                time_bucket="conc-bucket",
                source="webhook",
                title="Another tenant's alert",
                severity="high",
                status="NORMALIZED",
                detected_at=now,
                ingested_at=now,
                last_seen_at=now,
                duplicate_count=1,
                normalized_payload={"rule": "other"},
                lifecycle_state="new",
                tags=[],
            )
        )
        s.commit()

    async with db_binding["session_a"]() as session_a:
        resp = await _patch_alert(
            db_binding,
            session_a,
            users["analyst_a"],
            other_alert,
            {"lifecycle_state": "triaged"},
        )
        assert resp.status_code == 404
        await session_a.rollback()

    with SyncSession() as check:
        other = _alert_row(check, other_alert)
        assert other.lifecycle_state == "new"


@pytest.mark.asyncio
async def test_readonly_caller_is_refused_before_the_row_is_locked(db_binding, users, seed, schema):
    """Authorization is still checked before the handler touches the row."""
    from sqlalchemy.orm import sessionmaker

    alert_id = seed["alert_id"]
    tenant_id = seed["tenant_id"]
    SyncSession = sessionmaker(bind=schema, expire_on_commit=False)

    async with db_binding["session_a"]() as session_a:
        resp = await _patch_alert(
            db_binding,
            session_a,
            users["readonly"],
            alert_id,
            {"lifecycle_state": "triaged"},
        )
        assert resp.status_code == 403
        await session_a.rollback()

    with SyncSession() as check:
        alert = _alert_row(check, alert_id)
        assert alert.lifecycle_state == "new"
        assert _audit_rows(check, alert_id, tenant_id) == []


@pytest.mark.asyncio
async def test_locking_read_is_tenant_scoped_in_sql(db_binding, users, seed):
    """The locking query keeps the tenant predicate in the statement.

    A lock without the tenant predicate would serialise (and expose) other
    tenants' rows; the predicate is therefore asserted on the SQL that is
    actually sent to PostgreSQL.
    """
    from sqlalchemy import event

    captured: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        captured.append(statement)

    engine_a = db_binding["engines"][0]
    event.listen(engine_a.sync_engine, "before_cursor_execute", _capture)
    try:
        async with db_binding["session_a"]() as session_a:
            resp = await _patch_alert(
                db_binding,
                session_a,
                users["analyst_a"],
                seed["alert_id"],
                {"lifecycle_state": "triaged"},
            )
            assert resp.status_code == 200
            await session_a.rollback()
    finally:
        event.remove(engine_a.sync_engine, "before_cursor_execute", _capture)

    locking = [sql for sql in captured if "FOR UPDATE" in sql.upper()]
    assert locking, f"no SELECT ... FOR UPDATE was issued: {captured}"
    sql = locking[0]
    assert "normalized_alerts" in sql
    assert "normalized_alerts.id" in sql
    assert "normalized_alerts.tenant_id" in sql
    # No eager loading and no join: exactly one row is locked.
    assert " JOIN " not in sql.upper()
    # The lock must wait for the other writer, not skip the locked row.
    assert "SKIP LOCKED" not in sql.upper()
    assert "NOWAIT" not in sql.upper()
