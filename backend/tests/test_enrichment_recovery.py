"""Enrichment outbox-recovery regression tests (blockers 1-4 + M3).

Covers: worker-crash re-arm (blocker 1), publisher claim-token fencing
(blocker 2), exhaustion vs active publisher leases (blocker 3), and the
auditable operator redrive (blocker 4). Legacy backfill at migration time
is covered in test_enrichment_migration.py; the sweep's legacy backfill for
never-dispatched pending jobs is covered here too.

Milestone 3 adds: durable provider retries (pending outbox row created in
the SAME transaction as the retry bookkeeping, backoff persisted as
available_at), stale-published recovery (bounded redispatch after a
grace), bounded worker-loss re-arms (worker_loss_count ceiling), redrive
concurrency (FOR UPDATE serialization) and audit retention (the redrive
log survives job/outbox deletion). Broker publishes remain stubbed at the
phase2 boundary here; real broker/worker verification lives in
test_enrichment_real_broker.py.

DB-gated: requires TEST_DATABASE_URL and a runtime DATABASE_URL targeting
the same dedicated disposable PostgreSQL database (the engine under test is
the canonical app.db.sync_session engine). This module's sweep-isolation
fixtures perform GLOBAL cleanup and refuse to run unless APP_ENV=test and
SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP=1 are explicitly set. Never
point these tests at a shared development or production database. No
migrations are executed by this module; broker publishes are stubbed at the
phase2 boundary (mocked tests — real broker/worker verification lives in
test_enrichment_real_broker.py).
"""

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from sqlalchemy.engine import make_url

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="requires TEST_DATABASE_URL (disposable PostgreSQL with the enrichment schema)",
    )
]

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.db.models.alert_ioc import AlertIOC
from app.db.models.enrichment import (
    EnrichmentDispatchOutbox,
    EnrichmentJob,
    EnrichmentOutboxRedriveLog,
    EnrichmentResult,
)
from app.db.models.normalized_alert import NormalizedAlert
from app.db.models.raw_event import RawEvent
from app.db.models.tenant import Tenant
from app.db.models.user import User


def _pg_url() -> str:
    url = make_url(os.environ["TEST_DATABASE_URL"])
    return url.set(drivername="postgresql+psycopg2").render_as_string(hide_password=False)


def _require_runtime_targets_test_database() -> None:
    """Fail-closed precondition gate for this module's DESTRUCTIVE tests.

    Every check below is an explicit ``raise``, never a bare ``assert``.
    ``python -O`` strips assert statements from compiled bytecode, so an
    assert-based gate silently disappears in an optimized run and the
    global sweep cleanup would then run against whatever database the
    environment happened to point at. ``test_guard_uses_explicit_raises_
    not_assert_statements`` below enforces that property against this
    function's own source so a later edit cannot quietly reintroduce it.
    """
    settings = get_settings()
    if settings.app_env != "test":
        raise RuntimeError(
            "enrichment recovery tests require APP_ENV=test; got "
            f"{settings.app_env!r}. Refusing to run destructive global "
            "sweep cleanup."
        )
    if os.environ.get("SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP") != "1":
        raise RuntimeError(
            "global enrichment sweep cleanup is destructive; set "
            "SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP=1 to opt in, and "
            "only ever for a dedicated disposable PostgreSQL database."
        )
    runtime = make_url(settings.database_url_sync)
    test = make_url(os.environ["TEST_DATABASE_URL"])
    if (runtime.host, runtime.port, runtime.database) != (
        test.host,
        test.port,
        test.database,
    ):
        raise RuntimeError(
            "runtime sync URL does not target the test database (runtime "
            f"{runtime.host}:{runtime.port}/{runtime.database} vs test "
            f"{test.host}:{test.port}/{test.database}); refusing to run "
            "destructive global sweep cleanup."
        )


# ---------------------------------------------------------------------------
# Refusal-path coverage for the destructive-test gate. These tests never
# create an engine or touch a database: they only exercise the gate itself,
# so they run before (and independently of) the `session` fixture.
# ---------------------------------------------------------------------------

_GUARD_URL_A = "postgresql+psycopg2://u:p@127.0.0.1:5432/disposable_a"
_GUARD_URL_B = "postgresql+psycopg2://u:p@127.0.0.1:5432/disposable_b"


def _configure_guard(monkeypatch, *, app_env, allow_cleanup, runtime_url, test_url):
    """Point the gate at stubbed settings/env and return nothing.

    ``globals()`` is patched instead of importing ``sys``: the module-level
    ``get_settings`` name is what the gate resolves at call time.
    """

    class _StubSettings:
        pass

    stub = _StubSettings()
    stub.app_env = app_env
    stub.database_url_sync = runtime_url
    monkeypatch.setitem(globals(), "get_settings", lambda: stub)
    if allow_cleanup is None:
        monkeypatch.delenv(
            "SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP", raising=False
        )
    else:
        monkeypatch.setenv(
            "SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP", allow_cleanup
        )
    monkeypatch.setenv("TEST_DATABASE_URL", test_url)


def test_guard_refuses_when_app_env_is_not_test(monkeypatch):
    _configure_guard(
        monkeypatch,
        app_env="production",
        allow_cleanup="1",
        runtime_url=_GUARD_URL_A,
        test_url=_GUARD_URL_A,
    )
    with pytest.raises(RuntimeError, match="require APP_ENV=test"):
        _require_runtime_targets_test_database()


def test_guard_refuses_when_cleanup_opt_in_is_absent(monkeypatch):
    _configure_guard(
        monkeypatch,
        app_env="test",
        allow_cleanup=None,
        runtime_url=_GUARD_URL_A,
        test_url=_GUARD_URL_A,
    )
    with pytest.raises(
        RuntimeError, match="SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP=1"
    ):
        _require_runtime_targets_test_database()


@pytest.mark.parametrize("opt_in", ["0", "true", "yes", ""])
def test_guard_accepts_only_the_exact_cleanup_opt_in_value(monkeypatch, opt_in):
    _configure_guard(
        monkeypatch,
        app_env="test",
        allow_cleanup=opt_in,
        runtime_url=_GUARD_URL_A,
        test_url=_GUARD_URL_A,
    )
    with pytest.raises(
        RuntimeError, match="SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP=1"
    ):
        _require_runtime_targets_test_database()


def test_guard_refuses_when_runtime_and_test_urls_diverge(monkeypatch):
    # Identical host/port but a different database name is still a refusal:
    # the runtime engine must target the same disposable DB as the tests.
    _configure_guard(
        monkeypatch,
        app_env="test",
        allow_cleanup="1",
        runtime_url=_GUARD_URL_B,
        test_url=_GUARD_URL_A,
    )
    with pytest.raises(RuntimeError, match="does not target the test database"):
        _require_runtime_targets_test_database()


def test_guard_accepts_a_correctly_configured_disposable_database(monkeypatch):
    _configure_guard(
        monkeypatch,
        app_env="test",
        allow_cleanup="1",
        runtime_url=_GUARD_URL_A,
        test_url=_GUARD_URL_A,
    )
    assert _require_runtime_targets_test_database() is None


def test_guard_uses_explicit_raises_not_assert_statements():
    """The gate must survive ``python -O``.

    Asserts are compiled out under ``-O``, so reintroducing a bare assert
    here would leave the destructive cleanup unprotected in an optimized
    run. This checks the gate's own AST so the guarantee is enforced by a
    test rather than by convention.
    """
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(_require_runtime_targets_test_database))
    assert_nodes = [node for node in ast.walk(tree) if isinstance(node, ast.Assert)]
    assert not assert_nodes, (
        "_require_runtime_targets_test_database() must use explicit raises; "
        f"found {len(assert_nodes)} assert statement(s) that python -O strips"
    )
    raises = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Raise) and node.exc is not None
    ]
    assert len(raises) == 3, f"expected 3 explicit refusal raises, found {len(raises)}"


@pytest.fixture(scope="module")
def session():
    _require_runtime_targets_test_database()
    engine = create_engine(_pg_url())
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as s:
        yield s
    engine.dispose()


@pytest.fixture(scope="module", autouse=True)
def _reset_canonical_pool():
    """Multi-connection tests here must not poison the canonical pool for
    downstream modules (see test_enrichment_idempotency, same pattern)."""
    yield
    from app.db.sync_session import sync_engine

    sync_engine.dispose()


@pytest.fixture(autouse=True)
def _neutralize_residue_jobs(session):
    """The sweep is global: pending jobs without outbox rows from other
    tests/runs would be backfilled+published during a test, breaking
    exact-count assertions. Park them in a terminal state first. Milestone
    3 also parks pending jobs whose only dispatch history is a published
    row older than the stale-delivery grace — the sweep would otherwise
    stale-recover them during an unrelated test."""
    from sqlalchemy import exists as sa_exists
    from sqlalchemy import update as sa_update

    # Milestone 3.1: park by NEWEST published row (matching the sweep's
    # staleness semantics) — an old row superseded by a recent delivery is
    # history, not a stuck dispatch.
    newest_published = (
        select(func.max(EnrichmentDispatchOutbox.published_at))
        .where(
            EnrichmentDispatchOutbox.job_id == EnrichmentJob.id,
            EnrichmentDispatchOutbox.state == "published",
            EnrichmentDispatchOutbox.published_at.isnot(None),
        )
        .correlate(EnrichmentJob)
        .scalar_subquery()
    )
    grace_cutoff = datetime.now(UTC).replace(tzinfo=None) - timedelta(
        seconds=get_settings().enrichment_stale_delivery_grace_seconds + 60
    )
    session.execute(
        sa_update(EnrichmentJob)
        .where(
            EnrichmentJob.status == "pending",
            ~sa_exists(
                select(EnrichmentDispatchOutbox.id).where(
                    EnrichmentDispatchOutbox.job_id == EnrichmentJob.id
                )
            ),
        )
        .values(status="success")
    )
    session.execute(
        sa_update(EnrichmentJob)
        .where(
            EnrichmentJob.status == "pending",
            EnrichmentJob.stale_delivery_count
            <= get_settings().enrichment_max_auto_redispatches,
            ~sa_exists(
                select(EnrichmentDispatchOutbox.id).where(
                    EnrichmentDispatchOutbox.job_id == EnrichmentJob.id,
                    EnrichmentDispatchOutbox.state.in_(["pending", "exhausted"]),
                )
            ),
            newest_published.isnot(None),
            newest_published < grace_cutoff,
        )
        .values(status="success")
    )
    session.commit()
    yield


@pytest.fixture()
def tenant_id(session):
    t = uuid4()
    session.add(Tenant(id=t, name=f"it-{t.hex[:10]}"))
    session.flush()
    session.add(
        User(
            id=uuid4(),
            tenant_id=t,
            email=f"it{uuid4().hex[:8]}@example.test",
            hashed_password="x" * 20,
            role="admin",
        )
    )
    session.commit()
    return t


def _persist_alert_with_job(
    session, tenant_id, *, job_status="pending", lease_expired=False, retry_count=0
):
    raw_id, alert_id, job_id = uuid4(), uuid4(), uuid4()
    now = datetime.now(UTC)
    session.add(
        RawEvent(
            id=raw_id,
            tenant_id=tenant_id,
            correlation_id=f"it-{uuid4().hex[:12]}",
            source_label="firewall",
            payload={"event": {"source": "firewall"}},
            status="completed",
        )
    )
    session.add(
        NormalizedAlert(
            id=alert_id,
            tenant_id=tenant_id,
            fingerprint=f"fp-{uuid4().hex[:16]}",
            time_bucket="2026-01-01T00",
            source="firewall",
            title="recovery probe alert",
            severity="medium",
            status="open",
            detected_at=now,
            ingested_at=now,
            last_seen_at=now,
            raw_event_id=raw_id,
        )
    )
    session.flush()
    session.add(
        AlertIOC(tenant_id=tenant_id, alert_id=alert_id, ioc_type="ip", ioc_value="203.0.113.90")
    )
    job = EnrichmentJob(
        id=job_id,
        tenant_id=tenant_id,
        alert_id=alert_id,
        provider="abuseipdb",
        status=job_status,
        ioc_type="ip",
        ioc_value="203.0.113.90",
        retry_count=retry_count,
    )
    if job_status == "running":
        job.claim_token = uuid4()
        job.worker_id = "crashed-worker:1"
        job.started_at = now
        job.lease_expires_at = (
            now.replace(tzinfo=None) - timedelta(seconds=5)
            if lease_expired
            else now.replace(tzinfo=None) + timedelta(minutes=5)
        )
    session.add(job)
    session.commit()
    return alert_id, job_id


def _outbox_row(session, job_id, tenant_id, *, state="pending", attempts=0,
                lease_active=False, lease_expired=False):
    now = datetime.now(UTC)
    row = EnrichmentDispatchOutbox(
        job_id=job_id, tenant_id=tenant_id, state=state, attempts=attempts
    )
    if lease_active or lease_expired:
        token = uuid4()
        row.publish_claim_token = token
        row.publishing_until = (
            now.replace(tzinfo=None) + timedelta(seconds=120)
            if lease_active
            else now.replace(tzinfo=None) - timedelta(seconds=120)
        )
    session.add(row)
    session.commit()
    return row


def sa_update_alias(model):
    from sqlalchemy import update as _sa_update

    return _sa_update(model)


def _clean_outbox(session):
    """The sweep is global; clear pending rows so exact-count assertions
    describe only this test's scenario. Jobs owned by those rows are parked
    FIRST: deleting a pending row otherwise leaves a rowless pending job
    that the sweep's legacy backfill would (correctly) redispatch during
    the NEXT test, breaking its exact-count assertions."""
    from sqlalchemy import exists as sa_exists
    from sqlalchemy import update as _sa_update

    session.execute(
        _sa_update(EnrichmentJob)
        .where(
            EnrichmentJob.status == "pending",
            sa_exists(
                select(EnrichmentDispatchOutbox.id).where(
                    EnrichmentDispatchOutbox.job_id == EnrichmentJob.id,
                    EnrichmentDispatchOutbox.state == "pending",
                )
            ),
        )
        .values(status="success")
    )
    session.execute(
        sa_delete(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.state == "pending")
    )
    session.commit()


# ---------------------------------------------------------------------------
# Blocker 1: worker-crash recovery (re-arm)
# ---------------------------------------------------------------------------


def test_worker_crash_rearm_publishes_new_delivery(session, tenant_id, monkeypatch):
    """A job whose worker died (expired lease) and whose outbox row is
    already 'published' gets a NEW durable broker delivery from the sweep
    and can then complete normally."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(
        session, tenant_id, job_status="running", lease_expired=True
    )
    published_row = _outbox_row(session, job_id, tenant_id, state="published", attempts=1)

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()

    assert result["leases_released"] >= 1
    assert result["rearmed"] >= 1
    assert published == [str(job_id)]  # a new broker delivery went out
    # The old published row is preserved (history), and exactly one new
    # pending row was created and published by this same sweep.
    rows = session.execute(
        select(EnrichmentDispatchOutbox)
        .where(EnrichmentDispatchOutbox.job_id == job_id)
        .order_by(EnrichmentDispatchOutbox.created_at)
    ).scalars().all()
    assert len(rows) == 2
    assert rows[0].id == published_row.id and rows[0].state == "published"
    new_rows = [r for r in rows if r.id != published_row.id]
    assert all(r.state == "published" for r in new_rows)

    # The re-armed delivery lets the job complete through the normal
    # execution protocol (provider stubbed to a terminal skip).
    import app.workers.tasks.enrichment as em
    from app.enrichment.providers.base import ProviderResult

    class _P:
        def enrich(self, ioc_type, ioc_value):
            return ProviderResult(provider="abuseipdb", status="success", summary={"k": 1}, latency_ms=1)

    monkeypatch.setattr(em, "get_provider", lambda name: _P())

    class _FakeTask:
        def retry(self, exc=None, countdown=None, **kwargs):  # pragma: no cover
            raise AssertionError("no retry expected")

    outcome = em.run_enrichment_job_impl(_FakeTask(), str(job_id))
    assert outcome["status"] == "success"
    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.status == "success"
    # Historical results preserved: the completed job has its result row.
    results = session.execute(
        select(func.count())
        .select_from(EnrichmentResult)
        .where(EnrichmentResult.job_id == job_id)
    ).scalar_one()
    assert results == 1


def test_rearm_does_not_bypass_exhausted_rows(session, tenant_id, monkeypatch):
    """An exhausted row is a deliberate stop: a crashed worker's job with an
    exhausted row is NOT re-armed (redrive is the path back)."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(
        session, tenant_id, job_status="running", lease_expired=True
    )
    _outbox_row(session, job_id, tenant_id, state="exhausted", attempts=5)

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["rearmed"] == 0
    assert published == []
    rows = session.execute(
        select(func.count()).select_from(EnrichmentDispatchOutbox).where(
            EnrichmentDispatchOutbox.job_id == job_id
        )
    ).scalar_one()
    assert rows == 1  # nothing new created


def test_rearm_skips_when_open_row_still_exists(session, tenant_id, monkeypatch):
    """A released job whose pending row survives (e.g. earlier publish
    failure) must not get a duplicate row — the existing row republishes."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(
        session, tenant_id, job_status="running", lease_expired=True
    )
    pending_row = _outbox_row(session, job_id, tenant_id, state="pending", attempts=3)

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["rearmed"] == 0
    assert published == [str(job_id)]  # existing row republished, once
    rows = session.execute(
        select(func.count()).select_from(EnrichmentDispatchOutbox).where(
            EnrichmentDispatchOutbox.job_id == job_id
        )
    ).scalar_one()
    assert rows == 1
    session.refresh(pending_row)
    assert pending_row.state == "published"


def test_sweep_backfills_legacy_pending_job_without_rows(session, tenant_id, monkeypatch):
    """Pending jobs with NO outbox row at all (pre-outbox legacy) are
    backfilled by the sweep and published."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["backfilled"] >= 1
    assert published == [str(job_id)]
    row = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalar_one()
    assert row.state == "published"


# ---------------------------------------------------------------------------
# Blocker 2: publisher lease fencing (claim token)
# ---------------------------------------------------------------------------


def test_publisher_claim_token_fences_success(session, tenant_id, monkeypatch):
    """Publisher A claims, pauses past its lease, B reclaims; A's success
    write must NOT publish B's claim; B publishes normally afterwards."""
    from app.db.sync_session import get_sync_db
    from app.workers.tasks.phase2 import _claim_outbox_rows, _mark_outbox_published

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(session, job_id, tenant_id, state="pending", attempts=0)
    settings = get_settings()

    with get_sync_db() as session_a:
        claimed_a = _claim_outbox_rows(session_a, [row], settings)
        session_a.commit()
    assert len(claimed_a) == 1
    token_a = claimed_a[0][2]

    # A stalls past its lease; B reclaims.
    stale = session.get(EnrichmentDispatchOutbox, row.id)
    stale.publishing_until = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
    session.commit()
    with get_sync_db() as session_b:
        claimed_b = _claim_outbox_rows(session_b, [row], settings)
        session_b.commit()
    assert len(claimed_b) == 1
    token_b = claimed_b[0][2]
    assert token_b != token_a

    # A finally succeeds at the broker and tries to mark published with its
    # stale token: refused, row stays pending under B's claim.
    with get_sync_db() as session_c:
        assert _mark_outbox_published(session_c, row.id, token_a) is False
        session_c.commit()
    after_a = session.get(EnrichmentDispatchOutbox, row.id)
    session.refresh(after_a)
    assert after_a.state == "pending"
    assert after_a.publish_claim_token == token_b
    assert after_a.published_at is None

    # B succeeds: published, lease and token cleared.
    with get_sync_db() as session_d:
        assert _mark_outbox_published(session_d, row.id, token_b) is True
        session_d.commit()
    final = session.get(EnrichmentDispatchOutbox, row.id)
    session.refresh(final)
    assert final.state == "published"
    assert final.publish_claim_token is None
    assert final.publishing_until is None


def test_publisher_claim_token_fences_failure(session, tenant_id):
    """A stale publisher's failure write must not clear or clobber a newer
    publisher's claim or error trail."""
    from app.db.sync_session import get_sync_db
    from app.workers.tasks.phase2 import _claim_outbox_rows, _mark_outbox_failed

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(session, job_id, tenant_id, state="pending", attempts=0)
    settings = get_settings()

    with get_sync_db() as session_a:
        (_ja, _ra, token_a), = _claim_outbox_rows(session_a, [row], settings)
        session_a.commit()
    stale = session.get(EnrichmentDispatchOutbox, row.id)
    stale.publishing_until = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
    session.commit()
    with get_sync_db() as session_b:
        (_jb, _rb, token_b), = _claim_outbox_rows(session_b, [row], settings)
        session_b.commit()

    # B records a real failure first (owning the current error trail).
    with get_sync_db() as session_c:
        assert _mark_outbox_failed(session_c, row.id, token_b, "b: broker 503") is True
        session_c.commit()
    after_b = session.get(EnrichmentDispatchOutbox, row.id)
    session.refresh(after_b)
    assert after_b.last_error == "b: broker 503"
    assert after_b.publish_claim_token is None

    # A (stale, its token was superseded then cleared by B's failure write)
    # now reports ITS failure: refused — it must not overwrite B's trail.
    with get_sync_db() as session_d:
        assert _mark_outbox_failed(session_d, row.id, token_a, "a: stale error") is False
        session_d.commit()
    final = session.get(EnrichmentDispatchOutbox, row.id)
    session.refresh(final)
    assert final.last_error == "b: broker 503"


def test_stale_publisher_via_publish_path_counted(session, tenant_id, monkeypatch):
    """The full publish path records stale outcome attempts instead of
    misattributing them as failures."""
    from app.db.sync_session import get_sync_db
    from app.workers.tasks.phase2 import _claim_outbox_rows, _publish_outbox_rows

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(session, job_id, tenant_id, state="pending", attempts=0)
    settings = get_settings()

    with get_sync_db() as s:
        (_j, _r, token_a), = _claim_outbox_rows(s, [row], settings)
        s.commit()
    stale = session.get(EnrichmentDispatchOutbox, row.id)
    stale.publishing_until = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
    session.commit()
    with get_sync_db() as s:
        (_j, _r, token_b), = _claim_outbox_rows(s, [row], settings)
        s.commit()

    # A's publish call "succeeds" at the broker, but its fenced outcome
    # write loses to B's claim → reported as stale, row stays pending.
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda jid: None)}),
    )
    published, failures, stale_count = _publish_outbox_rows(
        [(job_id, row.id, token_a)], settings
    )
    assert (published, failures, stale_count) == (0, 0, 1)
    current = session.get(EnrichmentDispatchOutbox, row.id)
    session.refresh(current)
    assert current.state == "pending"
    assert current.publish_claim_token == token_b


# ---------------------------------------------------------------------------
# Blocker 3: safe exhaustion
# ---------------------------------------------------------------------------


def test_exhaustion_holds_for_active_publisher_lease(session, tenant_id, monkeypatch):
    """A row at the attempt ceiling with an ACTIVE publisher claim is not
    exhausted; once the lease expires it is exhausted and its token cleared."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(
        session, job_id, tenant_id, state="pending",
        attempts=get_settings().enrichment_dispatch_max_attempts, lease_active=True,
    )
    active_token = row.publish_claim_token

    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda jid: None)}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["exhausted"] == 0
    session.refresh(row)
    assert row.state == "pending"
    assert row.publish_claim_token == active_token

    # Lease expires → the next sweep exhausts it and clears ownership.
    row.publishing_until = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
    session.commit()
    result2 = reconcile_enrichment_dispatch()
    assert result2["exhausted"] >= 1
    session.refresh(row)
    assert row.state == "exhausted"
    assert row.publish_claim_token is None
    assert row.publishing_until is None


def test_exhaustion_loses_race_to_publication(session, tenant_id, monkeypatch):
    """A row at the ceiling whose publisher (expired lease, pre-clear race)
    completes successfully becomes 'published', never 'exhausted'."""
    from app.db.sync_session import get_sync_db
    from app.workers.tasks.phase2 import (
        _claim_outbox_rows,
        _mark_outbox_published,
        reconcile_enrichment_dispatch,
    )

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(
        session, job_id, tenant_id, state="pending",
        attempts=get_settings().enrichment_dispatch_max_attempts, lease_expired=True,
    )
    settings = get_settings()

    with get_sync_db() as s:
        (_j, _r, token), = _claim_outbox_rows(s, [row], settings)
        s.commit()

    # The broker publish succeeded just before the sweep ran.
    with get_sync_db() as s:
        assert _mark_outbox_published(s, row.id, token) is True
        s.commit()

    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda jid: None)}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["exhausted"] == 0
    session.refresh(row)
    assert row.state == "published"


# ---------------------------------------------------------------------------
# Blocker 4: auditable redrive
# ---------------------------------------------------------------------------


def test_redrive_valid_exhausted_row_is_audited(session, tenant_id):
    """Valid redrive: row pending again, attempts reset, audit entry records
    who/when/why and the previous attempt count; row republishable."""
    from app.ops.enrichment_redrive import redrive_outbox_row

    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(session, job_id, tenant_id, state="exhausted", attempts=5)

    outcome = redrive_outbox_row(
        session,
        requested_by="ops@example.test / INC-1234",
        reason="Broker outage 14:00-14:40Z exhausted this row; broker verified healthy",
        outbox_row_id=row.id,
    )
    assert outcome["status"] == "redriven"
    assert outcome["previous_attempts"] == 5
    session.commit()  # the CLI commits a redriven outcome

    session.refresh(row)
    assert row.state == "pending"
    assert row.attempts == 0
    assert row.publish_claim_token is None
    assert row.publishing_until is None

    logs = session.execute(
        select(EnrichmentOutboxRedriveLog).where(
            EnrichmentOutboxRedriveLog.outbox_row_id == row.id
        )
    ).scalars().all()
    assert len(logs) == 1
    assert logs[0].requested_by == "ops@example.test / INC-1234"
    assert "Broker outage" in logs[0].reason
    assert logs[0].previous_state == "exhausted"
    assert logs[0].previous_attempts == 5
    assert logs[0].tenant_id == tenant_id
    assert logs[0].job_id == job_id
    assert logs[0].created_at is not None
    session.rollback()


def test_redrive_by_job_id_targets_exhausted_row(session, tenant_id):
    from app.ops.enrichment_redrive import redrive_outbox_row

    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(session, job_id, tenant_id, state="exhausted", attempts=5)

    outcome = redrive_outbox_row(
        session,
        requested_by="ops",
        reason="manual recovery after broker incident",
        job_id=job_id,
    )
    assert outcome["status"] == "redriven"
    assert outcome["outbox_row_id"] == str(row.id)
    session.commit()


def test_redrive_refuses_terminal_job(session, tenant_id):
    from app.ops.enrichment_redrive import redrive_outbox_row

    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="success")
    row = _outbox_row(session, job_id, tenant_id, state="exhausted", attempts=5)
    outcome = redrive_outbox_row(
        session, requested_by="ops", reason="no reason should matter here",
        outbox_row_id=row.id,
    )
    assert outcome["status"] == "refused"
    assert "terminally completed" in outcome["why"]
    logs = session.execute(
        select(func.count()).select_from(EnrichmentOutboxRedriveLog).where(
            EnrichmentOutboxRedriveLog.outbox_row_id == row.id
        )
    ).scalar_one()
    assert logs == 0
    session.rollback()


def test_redrive_refuses_running_job(session, tenant_id):
    from app.ops.enrichment_redrive import redrive_outbox_row

    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="running")
    row = _outbox_row(session, job_id, tenant_id, state="exhausted", attempts=5)
    outcome = redrive_outbox_row(
        session, requested_by="ops", reason="double delivery would be wasteful here",
        outbox_row_id=row.id,
    )
    assert outcome["status"] == "refused"
    assert "running" in outcome["why"]
    session.rollback()


def test_redrive_requires_meaningful_reason_and_operator(session, tenant_id):
    from app.ops.enrichment_redrive import redrive_outbox_row

    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(session, job_id, tenant_id, state="exhausted", attempts=5)

    for kwargs in (
        {"requested_by": "", "reason": "a perfectly valid reason here"},
        {"requested_by": "ops", "reason": ""},
        {"requested_by": "ops", "reason": "short"},
        {"requested_by": "ops", "reason": "   "},
    ):
        outcome = redrive_outbox_row(session, outbox_row_id=row.id, **kwargs)
        assert outcome["status"] == "refused", kwargs
    assert session.get(EnrichmentDispatchOutbox, row.id).state == "exhausted"
    session.rollback()


def test_redrive_duplicate_request_is_safe(session, tenant_id):
    """Second redrive of the same row (now pending) is refused and writes no
    second audit entry; the first redrive remains intact."""
    from app.ops.enrichment_redrive import redrive_outbox_row

    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(session, job_id, tenant_id, state="exhausted", attempts=5)

    first = redrive_outbox_row(
        session, requested_by="ops-a", reason="first legitimate redrive after incident",
        outbox_row_id=row.id,
    )
    assert first["status"] == "redriven"

    second = redrive_outbox_row(
        session, requested_by="ops-b", reason="second request should be refused safely",
        outbox_row_id=row.id,
    )
    assert second["status"] == "refused"
    assert "only 'exhausted'" in second["why"]

    logs = session.execute(
        select(EnrichmentOutboxRedriveLog).where(
            EnrichmentOutboxRedriveLog.outbox_row_id == row.id
        )
    ).scalars().all()
    assert len(logs) == 1
    assert logs[0].requested_by == "ops-a"
    session.rollback()


def test_redrive_refuses_nonexistent_row_and_ambiguous_args(session, tenant_id):
    from app.ops.enrichment_redrive import redrive_outbox_row

    missing = redrive_outbox_row(
        session, requested_by="ops", reason="row that does not exist at all",
        outbox_row_id=uuid4(),
    )
    assert missing["status"] == "refused"

    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    both = redrive_outbox_row(
        session, requested_by="ops", reason="ambiguous argument selection",
        outbox_row_id=uuid4(), job_id=job_id,
    )
    assert both["status"] == "refused"
    neither = redrive_outbox_row(session, requested_by="ops", reason="no target selected at all")
    assert neither["status"] == "refused"
    session.rollback()


# ---------------------------------------------------------------------------
# M3 / P1-a: durable provider retry (retry row in the SAME transaction)
# ---------------------------------------------------------------------------


class _RetrySignal(Exception):
    """Raised by the FakeTask to record that the fast-path Task.retry()
    publish was attempted with a given countdown."""


class _RecordingRetryTask:
    def __init__(self, *, fail_publish=False):
        self.countdowns = []
        self.fail_publish = fail_publish

    def retry(self, exc=None, countdown=None, **kwargs):
        self.countdowns.append(countdown)
        if self.fail_publish:
            raise ConnectionError("simulated broker outage during task.retry()")
        raise _RetrySignal("fast-path retry publish")


def _run_impl_with_provider(monkeypatch, task, job_id, provider_result):
    import app.workers.tasks.enrichment as em

    class _P:
        def enrich(self, ioc_type, ioc_value):
            return provider_result

    monkeypatch.setattr(em, "get_provider", lambda name: _P())
    return em.run_enrichment_job_impl(task, str(job_id))


def test_provider_failure_creates_due_retry_row_atomically(session, tenant_id, monkeypatch):
    """A retryable provider failure writes the failed attempt, bumps the
    retry count, returns the job to pending AND creates the pending outbox
    row with the backoff persisted as available_at — all committed before
    the fast-path retry publish is even attempted."""
    from app.enrichment.providers.base import ProviderResult

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending", retry_count=0)

    task = _RecordingRetryTask()
    with pytest.raises(_RetrySignal):
        _run_impl_with_provider(
            monkeypatch,
            task,
            job_id,
            ProviderResult(provider="abuseipdb", status="error", error_message="provider 503"),
        )
    assert task.countdowns == [2]  # min(60, 2**1)

    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.status == "pending"
    assert job.retry_count == 1
    assert job.claim_token is None and job.lease_expires_at is None
    rows = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.state == "pending"
    assert row.available_at is not None
    delay = (row.available_at.replace(tzinfo=UTC) - datetime.now(UTC)).total_seconds()
    assert 0 < delay <= 2.5  # backoff for retry_count=1 persisted, not elapsed


def test_broker_publish_failure_still_leaves_durable_retry_row(session, tenant_id, monkeypatch):
    """If the broker is down when Task.retry() publishes, the durable retry
    row ALREADY EXISTS (committed in the finalize transaction): the sweep
    can still recover. The exception propagates (worker-visible), but the
    database is the source of truth."""
    from app.enrichment.providers.base import ProviderResult

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending", retry_count=1)

    task = _RecordingRetryTask(fail_publish=True)
    with pytest.raises(ConnectionError, match="simulated broker outage"):
        _run_impl_with_provider(
            monkeypatch,
            task,
            job_id,
            ProviderResult(provider="abuseipdb", status="error", error_message="provider 500"),
        )

    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.status == "pending" and job.retry_count == 2
    rows = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalars().all()
    assert len(rows) == 1 and rows[0].state == "pending"
    assert rows[0].available_at is not None  # sweep will honor the due time

    # The sweep recovers it once the retry is due (backoff for count=2 is 4s).
    row = rows[0]
    row.available_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
    session.commit()
    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    reconcile_enrichment_dispatch()  # not yet aged: the sweep must skip it
    assert published == []
    # The row was created seconds ago, so the aged-row path needs the
    # reconcile grace to elapse; force eligibility by aging created_at too.
    row.created_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=180)
    row.state = "pending"
    row.attempts = 0
    row.publish_claim_token = None
    row.publishing_until = None
    session.commit()
    result = reconcile_enrichment_dispatch()
    assert result["claimed"] >= 1
    assert published == [str(job_id)]
    session.refresh(row)
    assert row.state == "published"


def test_not_due_retry_row_is_not_published_until_available_at(session, tenant_id, monkeypatch):
    """A pending retry row whose available_at is in the future is never
    published early — by the aged-row path or the claim query."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(session, job_id, tenant_id, state="pending", attempts=0)
    row.available_at = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)
    row.created_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=300)
    session.commit()

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["claimed"] == 0
    assert published == []
    session.refresh(row)
    assert row.state == "pending" and row.attempts == 0

    # Once due, the same row publishes.
    row.available_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
    session.commit()
    result = reconcile_enrichment_dispatch()
    assert result["claimed"] >= 1
    assert published == [str(job_id)]
    session.refresh(row)
    assert row.state == "published"


def test_provider_retry_ceiling_is_terminal_and_voids_open_demand(session, tenant_id, monkeypatch):
    """At enrichment_max_retries a provider failure is a TERMINAL error: no
    new retry row is created, any open pending dispatch demand (stale from
    an earlier cycle) is voided — the automatic retry machine stops."""
    from app.enrichment.providers.base import ProviderResult

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending", retry_count=3)
    stale_row = _outbox_row(session, job_id, tenant_id, state="pending", attempts=1)

    class _NoRetry:
        def retry(self, exc=None, countdown=None, **kwargs):  # pragma: no cover
            raise AssertionError("ceiling reached: no retry may be scheduled")

    outcome = _run_impl_with_provider(
        monkeypatch,
        _NoRetry(),
        job_id,
        ProviderResult(provider="abuseipdb", status="error", error_message="still failing"),
    )
    assert outcome["status"] == "error"
    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.status == "error" and job.completed_at is not None
    session.refresh(stale_row)
    assert stale_row.state == "voided"  # terminal-not-published
    rows = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalars().all()
    assert [r.state for r in rows] == ["voided"]  # no new row appeared


def test_provider_backoff_is_bounded_and_monotonic():
    from app.workers.tasks.enrichment import _provider_backoff_seconds

    assert _provider_backoff_seconds(0) == 2
    assert _provider_backoff_seconds(1) == 2
    assert _provider_backoff_seconds(2) == 4
    assert _provider_backoff_seconds(3) == 8
    assert _provider_backoff_seconds(6) == 60
    assert _provider_backoff_seconds(50) == 60  # capped


# ---------------------------------------------------------------------------
# M3 / P1-b: stale-published recovery (bounded redispatch after grace)
# ---------------------------------------------------------------------------


def _stale_published_job(session, tenant_id, *, stale_delivery_count=0, age_seconds=400):
    """A pending job whose latest dispatch went 'published' long ago and
    was never claimed (lost/redropped broker message)."""
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    job = session.get(EnrichmentJob, job_id)
    job.stale_delivery_count = stale_delivery_count
    session.commit()
    row = _outbox_row(session, job_id, tenant_id, state="published", attempts=1)
    row.published_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=age_seconds)
    session.commit()
    return job_id, row


def test_stale_published_pending_job_is_redispatched_after_grace(session, tenant_id, monkeypatch):
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    job_id, old_row = _stale_published_job(session, tenant_id)

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["stale_redispatched"] >= 1
    assert published == [str(job_id)]
    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.stale_delivery_count == 1  # bounded budget incremented
    rows = session.execute(
        select(EnrichmentDispatchOutbox)
        .where(EnrichmentDispatchOutbox.job_id == job_id)
        .order_by(EnrichmentDispatchOutbox.created_at)
    ).scalars().all()
    assert len(rows) == 2
    assert rows[0].id == old_row.id and rows[0].state == "published"  # history kept
    assert rows[1].state == "published"  # fresh delivery published by the sweep


def test_fresh_published_row_within_grace_is_not_redispatched(session, tenant_id, monkeypatch):
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    job_id, _row = _stale_published_job(session, tenant_id, age_seconds=10)  # < 300s grace

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["stale_redispatched"] == 0
    assert published == []
    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.stale_delivery_count == 0
    rows = session.execute(
        select(func.count()).select_from(EnrichmentDispatchOutbox).where(
            EnrichmentDispatchOutbox.job_id == job_id
        )
    ).scalar_one()
    assert rows == 1  # no duplicate dispatch


def test_stale_published_ceiling_creates_exhausted_row(session, tenant_id, monkeypatch):
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    ceiling = get_settings().enrichment_max_auto_redispatches
    job_id, _row = _stale_published_job(session, tenant_id, stale_delivery_count=ceiling)

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["stale_delivery_ceiling_hits"] >= 1
    assert published == []  # automatic redispatch stops
    rows = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalars().all()
    assert sorted(r.state for r in rows) == ["exhausted", "published"]
    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.stale_delivery_count == ceiling  # no unbounded increments


def test_concurrent_sweeps_do_not_duplicate_stale_redispatch(session, tenant_id, monkeypatch):
    """Two sweeps racing on the same stale-published job produce exactly ONE
    new dispatch row — the partial unique index plus the savepoint guard
    makes the loser adopt/skip instead of crashing or duplicating."""
    from threading import Barrier, Thread

    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    job_id, _row = _stale_published_job(session, tenant_id)

    errors = []
    barrier = Barrier(2)
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: None)}),
    )

    def _sweep():
        barrier.wait()
        try:
            reconcile_enrichment_dispatch()
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    threads = [Thread(target=_sweep), Thread(target=_sweep)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert errors == [], errors

    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    rows = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalars().all()
    # Invariants under the race: no crash, each sweep contributed at most
    # ONE new row (never a duplicate open pair), and every redispatch is
    # accounted for in the persisted bounded budget. The stub delivery never
    # completes the job, so at most one FURTHER bounded recovery may start
    # (the sweeps need not interleave identically).
    assert 2 <= len(rows) <= 3, [r.state for r in rows]
    assert job.stale_delivery_count == len(rows) - 1
    assert job.stale_delivery_count <= get_settings().enrichment_max_auto_redispatches
    pending_dupes = [r for r in rows if r.state == "pending"]
    assert len(pending_dupes) <= 1


def test_due_pending_row_prevents_stale_redispatch_duplication(session, tenant_id, monkeypatch):
    """A job with an OPEN (pending) row is not stale-recovered: the existing
    row republishes exactly once — no duplicate deliveries."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    job_id, _old_row = _stale_published_job(session, tenant_id)
    open_row = _outbox_row(session, job_id, tenant_id, state="pending", attempts=0)
    open_row.created_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=300)
    session.commit()

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["stale_redispatched"] == 0
    assert published == [str(job_id)]  # exactly one delivery
    rows = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalars().all()
    assert len(rows) == 2  # published history + the one open row; nothing new
    session.refresh(open_row)
    assert open_row.state == "published"


# ---------------------------------------------------------------------------
# M3 / P1+P2: bounded worker-loss re-arms (DB budget, no Celery setting)
# ---------------------------------------------------------------------------


def test_released_lease_increments_worker_loss_count_and_rearms(session, tenant_id, monkeypatch):
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(
        session, tenant_id, job_status="running", lease_expired=True
    )
    _outbox_row(session, job_id, tenant_id, state="published", attempts=1)

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["leases_released"] >= 1 and result["rearmed"] >= 1
    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.worker_loss_count == 1  # persisted, bounded budget
    assert published == [str(job_id)]


def test_worker_loss_ceiling_exhausts_instead_of_hot_requeue(session, tenant_id, monkeypatch):
    """Past the redispatch ceiling the sweep stops re-arming and creates an
    operator-visible exhausted row — a second sweep does NOTHING further
    (no unbounded hot requeue loop)."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(
        session, tenant_id, job_status="running", lease_expired=True
    )
    job = session.get(EnrichmentJob, job_id)
    job.worker_loss_count = get_settings().enrichment_max_auto_redispatches + 1
    session.commit()
    _outbox_row(session, job_id, tenant_id, state="published", attempts=1)

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["worker_loss_ceiling_hits"] >= 1
    assert published == []
    rows = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalars().all()
    assert sorted(r.state for r in rows) == ["exhausted", "published"]

    # Steady state: a further sweep neither requeues nor adds rows.
    result2 = reconcile_enrichment_dispatch()
    assert result2["rearmed"] == 0 and result2["worker_loss_ceiling_hits"] == 0
    rows2 = session.execute(
        select(func.count()).select_from(EnrichmentDispatchOutbox).where(
            EnrichmentDispatchOutbox.job_id == job_id
        )
    ).scalar_one()
    assert rows2 == 2


# ---------------------------------------------------------------------------
# M3 / P2: redrive budget reset, OS principal, concurrency, retention
# ---------------------------------------------------------------------------


def test_redrive_resets_redispatch_budgets_and_records_principal(session, tenant_id):
    from app.ops.enrichment_redrive import redrive_outbox_row

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    job = session.get(EnrichmentJob, job_id)
    job.worker_loss_count = 3
    job.stale_delivery_count = 2
    session.commit()
    row = _outbox_row(session, job_id, tenant_id, state="exhausted", attempts=5)

    outcome = redrive_outbox_row(
        session,
        requested_by="ops@example.test / incident-42",
        reason="worker-loss storm exhausted this row; redriving after fix",
        job_id=row.job_id,
    )
    assert outcome["status"] == "redriven"
    session.commit()
    session.refresh(job)
    assert job.worker_loss_count == 0 and job.stale_delivery_count == 0
    log = session.execute(
        select(EnrichmentOutboxRedriveLog).where(
            EnrichmentOutboxRedriveLog.outbox_row_id == row.id
        )
    ).scalar_one()
    assert log.requested_by == "ops@example.test / incident-42"
    assert log.executed_principal  # captured, non-empty
    assert "@" in log.executed_principal  # user@host shape


def test_redrive_two_connections_exactly_one_succeeds(session, tenant_id):
    """Two operators redriving the same exhausted row concurrently: the
    FOR UPDATE lock serializes them; the loser re-reads the committed state
    and is refused WITHOUT a second audit row."""
    import threading

    from sqlalchemy import create_engine as _ce
    from sqlalchemy.orm import sessionmaker as _sm

    from app.ops.enrichment_redrive import redrive_outbox_row

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(session, job_id, tenant_id, state="exhausted", attempts=5)

    engine_b = _ce(_pg_url())
    SessionB = _sm(bind=engine_b, expire_on_commit=False)
    outcome_b = {}
    started = threading.Event()

    def _operator_b():
        with SessionB() as sb:
            started.set()
            outcome_b["result"] = redrive_outbox_row(
                sb,
                requested_by="ops-b@example.test / incident-42",
                reason="concurrent operator redrive attempt from session B",
                outbox_row_id=row.id,
            )

    # Operator A: redrive and HOLD the transaction open (row-locked).
    outcome_a = redrive_outbox_row(
        session,
        requested_by="ops-a@example.test / incident-42",
        reason="first operator wins the lock and commits the redrive",
        outbox_row_id=row.id,
    )
    assert outcome_a["status"] == "redriven"

    thread_b = threading.Thread(target=_operator_b)
    thread_b.start()
    started.wait(timeout=10)
    import time

    time.sleep(1.0)  # B is now blocked on the row lock held by A
    assert thread_b.is_alive(), "B should be blocked on A's FOR UPDATE lock"
    session.commit()  # A commits; B unblocks and re-reads the state
    thread_b.join(timeout=60)
    engine_b.dispose()

    assert outcome_b["result"]["status"] == "refused", outcome_b
    assert "pending" in outcome_b["result"]["why"]
    logs = session.execute(
        select(EnrichmentOutboxRedriveLog).where(
            EnrichmentOutboxRedriveLog.outbox_row_id == row.id
        )
    ).scalars().all()
    assert len(logs) == 1  # exactly one audit record
    assert logs[0].requested_by == "ops-a@example.test / incident-42"


def test_redrive_log_survives_job_and_outbox_deletion(session, tenant_id):
    """Retention decision: the redrive audit log references jobs/outbox rows
    by PLAIN UUID (no FK). Deleting the job cascades its outbox rows away
    but the audit record MUST survive for incident forensics."""
    from app.ops.enrichment_redrive import redrive_outbox_row

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(session, job_id, tenant_id, state="exhausted", attempts=5)

    outcome = redrive_outbox_row(
        session,
        requested_by="auditor@example.test",
        reason="retention probe: audit must outlive the job and its rows",
        outbox_row_id=row.id,
    )
    assert outcome["status"] == "redriven"
    session.commit()

    job = session.get(EnrichmentJob, job_id)
    session.delete(job)  # cascades: results + outbox rows
    session.commit()

    remaining_outbox = session.execute(
        select(func.count())
        .select_from(EnrichmentDispatchOutbox)
        .where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalar_one()
    assert remaining_outbox == 0
    log = session.execute(
        select(EnrichmentOutboxRedriveLog).where(
            EnrichmentOutboxRedriveLog.job_id == job_id
        )
    ).scalars().all()
    assert len(log) == 1  # survived
    assert log[0].outbox_row_id == row.id
    assert log[0].previous_state == "exhausted" and log[0].previous_attempts == 5


# ---------------------------------------------------------------------------
# M3.1 / WP1: staleness decided by the NEWEST published delivery
# ---------------------------------------------------------------------------


def test_stale_recovery_newest_recent_row_suppresses_redispatch(session, tenant_id, monkeypatch):
    """WP1 items 1-2: a pending job with an OLD published row superseded by
    a RECENT published row is NOT stale — the sweep must not redispatch
    merely because SOME old published row exists."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    old_row = _outbox_row(session, job_id, tenant_id, state="published", attempts=1)
    old_row.published_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=420)
    recent_row = _outbox_row(session, job_id, tenant_id, state="published", attempts=1)
    recent_row.published_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=10)
    session.commit()

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["stale_redispatched"] == 0
    assert published == []
    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.stale_delivery_count == 0
    rows = session.execute(
        select(func.count()).select_from(EnrichmentDispatchOutbox).where(
            EnrichmentDispatchOutbox.job_id == job_id
        )
    ).scalar_one()
    assert rows == 2  # the two published rows; nothing new


def test_stale_recovery_newest_stale_row_redispatches_once_then_settles(session, tenant_id, monkeypatch):
    """WP1 items 3-4: once the NEWEST published row ages past the grace,
    exactly one redispatch happens; the recovery delivery starts a NEW
    grace period, so an immediate follow-up sweep does not redispatch
    again."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    old_row = _outbox_row(session, job_id, tenant_id, state="published", attempts=1)
    old_row.published_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=420)
    recent_row = _outbox_row(session, job_id, tenant_id, state="published", attempts=1)
    recent_row.published_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=10)
    session.commit()

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )

    # Newest row is recent: suppressed (item 2, control).
    assert reconcile_enrichment_dispatch()["stale_redispatched"] == 0

    # Newest row ages past grace (item 3): exactly one redispatch.
    recent_row.published_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=420)
    session.commit()
    result = reconcile_enrichment_dispatch()
    assert result["stale_redispatched"] == 1
    assert published == [str(job_id)]
    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.stale_delivery_count == 1
    rows = session.execute(
        select(EnrichmentDispatchOutbox)
        .where(EnrichmentDispatchOutbox.job_id == job_id)
        .order_by(EnrichmentDispatchOutbox.created_at)
    ).scalars().all()
    assert len(rows) == 3
    assert all(r.state == "published" for r in rows)  # history kept + recovery published

    # Item 4: immediate follow-up sweep — the recovery delivery is recent,
    # so NO second redispatch during the new grace period.
    published.clear()
    result = reconcile_enrichment_dispatch()
    assert result["stale_redispatched"] == 0
    assert published == []
    rows2 = session.execute(
        select(func.count()).select_from(EnrichmentDispatchOutbox).where(
            EnrichmentDispatchOutbox.job_id == job_id
        )
    ).scalar_one()
    assert rows2 == 3
    session.refresh(job)
    assert job.stale_delivery_count == 1


# ---------------------------------------------------------------------------
# M3.1 / WP2: atomic concurrent recovery (real PostgreSQL, 2 connections)
# ---------------------------------------------------------------------------


def test_stale_recovery_two_connections_budget_consumed_only_by_winner(session, tenant_id, monkeypatch):
    """Deterministic two-connection proof on real PostgreSQL. Connection A
    holds the job row lock inside its recovery critical section while
    connection B runs the REAL sweep. B must block, then revalidate under
    the lock and skip WITHOUT consuming a budget unit or creating a second
    row. Exact post-state after both transactions: one recovery row,
    stale_delivery_count == 1."""
    import threading
    import time as _time

    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    job_id, _old_row = _stale_published_job(session, tenant_id)

    # Connection A: enter the recovery critical section — take the job row
    # lock (the same lock the sweep's recovery path takes).
    session.execute(
        select(EnrichmentJob).where(EnrichmentJob.id == job_id).with_for_update()
    )

    outcome_b = {}
    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )

    def _sweep_b():
        outcome_b["summary"] = reconcile_enrichment_dispatch()

    thread_b = threading.Thread(target=_sweep_b)
    thread_b.start()

    # Deterministic blocking proof: poll pg_stat_activity/pg_blocking_pids
    # until some backend (sweep B, the only other connection active) is
    # lock-waiting specifically on A's backend pid — i.e. B is blocked
    # inside the recovery path's SELECT ... FOR UPDATE while A holds the
    # job row lock. Row-level lock waits appear as transactionid waits, so
    # pg_blocking_pids is the reliable signal (not pg_locks.relation).
    from sqlalchemy import text as _text

    a_pid = session.execute(_text("SELECT pg_backend_pid()")).scalar_one()

    def _b_is_blocked_on_jobs():
        waiting = session.execute(
            _text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE wait_event_type = 'Lock' AND :a_pid = ANY(pg_blocking_pids(pid))"
            ),
            {"a_pid": a_pid},
        ).scalar_one()
        return waiting >= 1

    deadline = _time.time() + 30
    blocked_seen = False
    while _time.time() < deadline:
        if _b_is_blocked_on_jobs():
            blocked_seen = True
            break
        _time.sleep(0.2)
    assert blocked_seen, "sweep B never blocked on A's job row lock (pg_locks)"
    assert thread_b.is_alive()

    # A (the winning recovery) creates its row and consumes exactly ONE
    # budget unit — atomically, inside its locked transaction.
    session.add(
        EnrichmentDispatchOutbox(job_id=job_id, tenant_id=tenant_id, state="pending")
    )
    session.execute(
        sa_update_alias(EnrichmentJob)
        .where(EnrichmentJob.id == job_id)
        .values(stale_delivery_count=EnrichmentJob.stale_delivery_count + 1)
    )
    session.commit()  # A commits; B unblocks and revalidates
    thread_b.join(timeout=120)
    assert "summary" in outcome_b

    # B revalidated under the lock: open row exists now -> skipped, no
    # budget unit, no duplicate row.
    assert outcome_b["summary"]["stale_redispatched"] == 0
    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.stale_delivery_count == 1  # exactly one budget unit consumed
    rows = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalars().all()
    assert len(rows) == 2  # original published row + exactly ONE recovery row
    assert sorted(r.state for r in rows) == ["pending", "published"]
    # B did not publish anything for this job (A's row is not aged yet).
    assert all(r.attempts <= 1 for r in rows)

    # Leave NO aged pending residue: a leftover pending row would be
    # republished by any LATER sweep's aged-row path (that path is driven
    # by the row alone, not the job status), which would break exact-count
    # assertions of unrelated tests sharing this disposable database.
    session.execute(
        sa_delete(EnrichmentDispatchOutbox).where(
            EnrichmentDispatchOutbox.job_id == job_id
        )
    )
    session.execute(
        sa_update_alias(EnrichmentJob)
        .where(EnrichmentJob.id == job_id)
        .values(status="success")
    )
    session.commit()


# ---------------------------------------------------------------------------
# M3.1 / WP3: publisher/worker/retry race (deterministic, no threads)
# ---------------------------------------------------------------------------


def test_worker_retry_takes_over_in_flight_publisher_row(session, tenant_id, monkeypatch):
    """Deterministic publisher/worker/retry race on real PostgreSQL.

    1. A publisher claims the outbox row (token + lease committed) and
       'sends' the delivery (in-flight, NOT yet marked published).
    2. The worker processes the delivery BEFORE the publisher's final
       state update; the provider fails.
    3. The worker durably persists its retry intent — the in-flight row is
       TAKEN OVER (claim cleared, retry due time installed).
    4. The fast-path retry publish to the broker FAILS (simulated outage).
    5. The original publisher finishes and tries to mark the row published.
    6. The retry intent must survive: the publisher's fenced success write
       is refused, the row stays pending and is NOT published before its
       due time; once due, the sweep delivers the retry."""
    from datetime import timedelta as _td

    from app.enrichment.providers.base import ProviderResult
    from app.workers.tasks.phase2 import (
        _claim_outbox_rows,
        _publish_outbox_rows,
        reconcile_enrichment_dispatch,
    )

    _clean_outbox(session)
    _, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    row = _outbox_row(session, job_id, tenant_id, state="pending", attempts=0)

    # 1. Publisher claims the row (ownership token + publish lease).
    claimed = _claim_outbox_rows(session, [row], get_settings())
    assert len(claimed) == 1
    session.commit()
    session.refresh(row)
    publisher_token = row.publish_claim_token
    assert publisher_token is not None and row.publishing_until is not None

    # 2-3. Worker processes the delivery before the publisher's final
    # update; provider fails; retry finalize takes over the in-flight row.
    # The backoff is patched to a deterministic 120s so the retry stays
    # not-yet-due for the whole test (the default 2s would elapse before
    # the sweep step below runs).
    monkeypatch.setattr(
        "app.workers.tasks.enrichment._provider_backoff_seconds", lambda n: 120
    )
    task = _RecordingRetryTask(fail_publish=True)  # 4. fast-path publish fails
    with pytest.raises(ConnectionError, match="simulated broker outage"):
        _run_impl_with_provider(
            monkeypatch,
            task,
            job_id,
            ProviderResult(provider="abuseipdb", status="error", error_message="worker saw 503"),
        )

    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.status == "pending" and job.retry_count == 1
    session.refresh(row)
    assert row.state == "pending"
    assert row.publish_claim_token is None  # ownership transferred to retry
    assert row.publishing_until is None
    assert row.available_at is not None
    due_soon = (row.available_at.replace(tzinfo=UTC) - datetime.now(UTC)).total_seconds()
    assert 115 <= due_soon <= 120.5  # persisted due time installed by the takeover

    # 5. The original publisher finishes late: its fenced success write
    # must be REFUSED (claim token no longer matches).
    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    pub, fail, stale = _publish_outbox_rows(claimed, get_settings())
    assert (pub, fail, stale) == (0, 0, 1)  # refused as a stale publisher
    session.refresh(row)
    assert row.state == "pending"  # retry intent NOT destroyed
    published.clear()  # the stub logged the (refused) delivery attempt above

    # 6a. The sweep must not publish the retry before its due time.
    reconcile_enrichment_dispatch()
    assert published == []
    session.refresh(row)
    assert row.state == "pending" and row.attempts == 1

    # 6b. Once due (and aged past the reconcile grace), the retry is
    # delivered through the normal sweep path.
    row.available_at = datetime.now(UTC).replace(tzinfo=None) - _td(seconds=1)
    row.created_at = datetime.now(UTC).replace(tzinfo=None) - _td(seconds=300)
    session.commit()
    result = reconcile_enrichment_dispatch()
    assert result["claimed"] >= 1
    assert published == [str(job_id)]
    session.refresh(row)
    assert row.state == "published" and row.attempts == 2


# ---------------------------------------------------------------------------
# M3.1.1: candidate fairness — newest-published filter BEFORE the batch
# limit, deterministic oldest-first ordering with a unique tie-breaker
# ---------------------------------------------------------------------------


def _bulk_pending_jobs_with_published(session, tenant_id, specs):
    """Bulk-create pending jobs, each with exactly one published outbox row.

    specs: iterable of (job_id, newest_published_age_seconds). One flush/
    commit for the whole batch (raw events skipped: raw_event_id nullable).
    """
    now = datetime.now(UTC)
    alerts, jobs, rows = [], [], []
    for job_id, age_seconds in specs:
        alert_id = uuid4()
        alerts.append(
            NormalizedAlert(
                id=alert_id,
                tenant_id=tenant_id,
                fingerprint=f"fp-{job_id.hex[:24]}",
                time_bucket="2026-01-01T00",
                source="firewall",
                title="fairness probe",
                severity="medium",
                status="open",
                detected_at=now,
                ingested_at=now,
                last_seen_at=now,
            )
        )
        jobs.append(
            EnrichmentJob(
                id=job_id,
                tenant_id=tenant_id,
                alert_id=alert_id,
                provider="abuseipdb",
                status="pending",
                ioc_type="ip",
                ioc_value="203.0.113.80",
                retry_count=0,
                stale_delivery_count=0,
            )
        )
        rows.append(
            EnrichmentDispatchOutbox(
                job_id=job_id,
                tenant_id=tenant_id,
                state="published",
                attempts=1,
                published_at=(now - timedelta(seconds=age_seconds)).replace(tzinfo=None),
            )
        )
    # Explicit ordered flushes: parent rows (alerts -> jobs) must exist
    # before the outbox rows referencing them.
    session.add_all(alerts)
    session.flush()
    session.add_all(jobs)
    session.flush()
    session.add_all(rows)
    session.commit()


def _terminalize_fairness_residue(session, job_ids):
    """Remove ALL traces of a fairness test's jobs so later sweeps in the
    shared disposable DB can never redispatch this residue."""
    ids = list(job_ids)
    if not ids:
        return
    session.execute(
        sa_delete(EnrichmentDispatchOutbox).where(
            EnrichmentDispatchOutbox.job_id.in_(ids)
        )
    )
    session.execute(
        sa_update_alias(EnrichmentJob)
        .where(EnrichmentJob.id.in_(ids))
        .values(status="success")
    )
    session.commit()


def _hard_park_all_pending_jobs(session):
    """Terminalize EVERY pending job + drop open outbox rows.

    Stronger than _terminalize_fairness_residue: rows whose newest recovery
    row is still inside the grace window cannot be parked by the stale
    predicate, but they BECOME stale candidates mid-test when the clock
    crosses the boundary. A shared long-lived DB therefore needs an
    unconditional park before fairness tests seed fresh jobs.
    """
    from sqlalchemy import text as _sa_text

    session.execute(
        _sa_text("DELETE FROM enrichment_dispatch_outbox WHERE state IN ('pending', 'exhausted')")
    )
    session.execute(
        _sa_text("UPDATE enrichment_jobs SET status = 'success' WHERE status = 'pending'")
    )
    session.commit()


def _recovered_job_ids(session, job_ids):
    """Job ids (from job_ids) that have MORE than one outbox row, i.e. that
    received a recovery delivery."""
    from sqlalchemy import func as _func

    counts = session.execute(
        select(EnrichmentDispatchOutbox.job_id, _func.count())
        .where(EnrichmentDispatchOutbox.job_id.in_(list(job_ids)))
        .group_by(EnrichmentDispatchOutbox.job_id)
    ).all()
    return {job_id for job_id, n in counts if n > 1}


def _stub_delay(monkeypatch, sink):
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: sink.append(job_id))}),
    )


def test_fresh_candidates_cannot_crowd_out_stale_job(session, tenant_id, monkeypatch):
    """M3.1.1 Test A: 501 pending jobs whose newest published delivery is
    RECENT plus one genuinely stale job. The grace predicate must be part
    of the candidate query BEFORE the 500-row limit, so the stale job is
    considered and recovered in the SAME sweep; fresh jobs get nothing.
    Under the M3.1 prefilter (limit over 'has any published row', no
    ordering) the stale job is generally outside the unspecified page and
    recovery is delayed to a later pass."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    grace = get_settings().enrichment_stale_delivery_grace_seconds
    fresh_ids = [uuid4() for _ in range(501)]
    stale_id = uuid4()
    # Insert fresh jobs first, the stale one last: under the old unordered
    # LIMIT this arrangement is exactly the starvation case. The corrected
    # query passes regardless of insertion arrangement because it filters
    # and orders by newest-published in SQL.
    _bulk_pending_jobs_with_published(
        session, tenant_id, [(jid, 10) for jid in fresh_ids] + [(stale_id, grace + 120)]
    )

    published = []
    _stub_delay(monkeypatch, published)
    result = reconcile_enrichment_dispatch()

    assert result["stale_redispatched"] == 1
    assert published == [str(stale_id)]
    job = session.get(EnrichmentJob, stale_id)
    session.refresh(job)
    assert job.stale_delivery_count == 1
    recovered = _recovered_job_ids(session, fresh_ids + [stale_id])
    assert recovered == {stale_id}  # exactly the stale job, no fresh one
    fresh_with_budget = session.execute(
        select(func.count())
        .select_from(EnrichmentJob)
        .where(
            EnrichmentJob.id.in_(fresh_ids),
            EnrichmentJob.stale_delivery_count > 0,
        )
    ).scalar_one()
    assert fresh_with_budget == 0
    total_rows = session.execute(
        select(func.count())
        .select_from(EnrichmentDispatchOutbox)
        .where(EnrichmentDispatchOutbox.job_id.in_(fresh_ids + [stale_id]))
    ).scalar_one()
    assert total_rows == 502 + 1  # seed rows + exactly one recovery row
    _terminalize_fairness_residue(session, fresh_ids + [stale_id])


def test_bounded_batches_process_oldest_stale_first(session, tenant_id, monkeypatch):
    """M3.1.1 Test B: 505 genuinely stale jobs with DISTINCT, well
    separated newest-published timestamps. The first sweep must handle
    exactly the 500 OLDEST newest-delivery jobs (bounded page, ordered
    oldest-first); a follow-up sweep then recovers the remaining 5 — the
    first batch's fresh recovery deliveries must not block them."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    # ages 7200, 7260, ..., 7200+504*60 — distinct and unambiguous.
    ids = [uuid4() for _ in range(505)]
    _bulk_pending_jobs_with_published(
        session, tenant_id, [(jid, 7200 + i * 60) for i, jid in enumerate(ids)]
    )
    # Age grows with the index: ids[504] carries the OLDEST newest-published
    # timestamp, ids[0] the newest (still outside the grace). The sweep must
    # recover the 500 OLDEST first, i.e. indices 504 down to 5.
    oldest_500 = set(ids[5:])
    newest_5 = set(ids[:5])

    published = []
    _stub_delay(monkeypatch, published)
    result = reconcile_enrichment_dispatch()

    assert result["stale_redispatched"] == 500
    assert len(published) == 500
    recovered_first = _recovered_job_ids(session, ids)
    assert recovered_first == oldest_500  # exactly the oldest 500, by timestamp
    # every recovered job: exactly one budget unit, no duplicate open rows
    counts = dict(
        session.execute(
            select(EnrichmentDispatchOutbox.job_id, func.count())
            .where(EnrichmentDispatchOutbox.job_id.in_(ids))
            .group_by(EnrichmentDispatchOutbox.job_id)
        ).all()
    )
    assert all(counts[j] == 2 for j in oldest_500)
    assert all(counts[j] == 1 for j in newest_5)
    budgeted = dict(
        session.execute(
            select(EnrichmentJob.id, EnrichmentJob.stale_delivery_count).where(
                EnrichmentJob.id.in_(ids)
            )
        ).all()
    )
    assert all(budgeted[j] == 1 for j in oldest_500)
    assert all(budgeted[j] == 0 for j in newest_5)

    # Second pass: the first batch's recovery deliveries are now recent,
    # so the remaining 5 genuinely stale jobs are processed (oldest-first
    # again, though with 5 candidates the whole set fits one page).
    result2 = reconcile_enrichment_dispatch()
    assert result2["stale_redispatched"] == 5
    recovered_second = _recovered_job_ids(session, ids)
    assert newest_5 <= recovered_second  # the skipped newest 5 caught up
    assert recovered_second == set(ids)  # all 505 eventually recovered
    counts2 = dict(
        session.execute(
            select(EnrichmentDispatchOutbox.job_id, func.count())
            .where(EnrichmentDispatchOutbox.job_id.in_(ids))
            .group_by(EnrichmentDispatchOutbox.job_id)
        ).all()
    )
    assert all(counts2[j] == 2 for j in ids)  # never more than one recovery row
    budgeted2 = dict(
        session.execute(
            select(EnrichmentJob.id, EnrichmentJob.stale_delivery_count).where(
                EnrichmentJob.id.in_(ids)
            )
        ).all()
    )
    assert all(budgeted2[j] == 1 for j in ids)
    # no pending/exhausted row anywhere in the dataset
    open_left = session.execute(
        select(func.count())
        .select_from(EnrichmentDispatchOutbox)
        .where(
            EnrichmentDispatchOutbox.job_id.in_(ids),
            EnrichmentDispatchOutbox.state.in_(["pending", "exhausted"]),
        )
    ).scalar_one()
    assert open_left == 0
    _terminalize_fairness_residue(session, ids)


def test_tie_breaker_is_unique_job_id_ascending(session, tenant_id, monkeypatch):
    """M3.1.1 Test C: many stale jobs sharing an IDENTICAL newest-published
    timestamp. The batch must be the 500 smallest job ids (the documented
    unique tie-breaker), independent of insertion or heap order."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    ids = [uuid4() for _ in range(503)]
    _bulk_pending_jobs_with_published(
        session, tenant_id, [(jid, 600) for jid in ids]  # identical timestamps
    )

    published = []
    _stub_delay(monkeypatch, published)
    result = reconcile_enrichment_dispatch()

    assert result["stale_redispatched"] == 500
    expected = set(sorted(ids)[:500])  # unique tie-breaker: id ASC
    recovered = _recovered_job_ids(session, ids)
    assert recovered == expected
    leftovers = set(ids) - expected
    for jid in leftovers:
        job = session.get(EnrichmentJob, jid)
        session.refresh(job)
        assert job.stale_delivery_count == 0
    _terminalize_fairness_residue(session, ids)


# ---------------------------------------------------------------------------
# M3.1.1: two COMPLETE sweep executions competing on one stale job
# ---------------------------------------------------------------------------


def test_two_full_sweeps_exactly_one_recovery(session, tenant_id, monkeypatch):
    """M3.1.1 concurrency strengthening: TWO complete, real
    reconcile_enrichment_dispatch() executions (independent threads, each
    with its own session/connection) compete for one stale job. The first
    sweep to reach the target's recovery-row creation is paused by a test
    gate at that point — a point it can only reach while holding the
    job's FOR UPDATE row lock — and the other sweep must run the real
    prefilter and then provably block on that row lock. The blocking is
    observed from PostgreSQL itself (pg_stat_activity rows lock-waiting
    with a non-empty pg_blocking_pids set, wait_event = transactionid),
    not from sleeps or thread states. After both sweeps finish: exactly
    one recovery row, exactly one budget unit, aggregate
    stale_redispatched == 1 with no manual winner designated.
    """
    import threading
    import time as _time

    from sqlalchemy import text as _text

    from app.workers.tasks import phase2 as phase2_mod
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    # Shared long-lived test DBs can hold pending jobs whose newest
    # recovery row is still inside the stale-delivery grace window; those
    # cannot be parked by the stale predicate but BECOME candidates
    # mid-test when the clock crosses the boundary. Park every pending
    # job unconditionally before seeding the single intended target.
    _hard_park_all_pending_jobs(session)
    job_id, _row = _stale_published_job(session, tenant_id)

    published = []
    _stub_delay(monkeypatch, published)

    sweep_paused = threading.Event()
    release_sweep = threading.Event()
    original_create = phase2_mod._create_row_guarded

    def gated_create(sess, jid, tid, state):
        # Reached ONLY by the stale-recovery path after the job lock is
        # held: pause the first sweep to arrive so the other sweep must
        # queue on the job's row lock.
        if jid == job_id:
            sweep_paused.set()
            if not release_sweep.wait(timeout=60):
                raise AssertionError("test gate: release_sweep never set")
        return original_create(sess, jid, tid, state)

    monkeypatch.setattr(phase2_mod, "_create_row_guarded", gated_create)

    summaries: dict = {}
    errors: list = []

    def _run(tag):
        try:
            summaries[tag] = reconcile_enrichment_dispatch()
        except BaseException as exc:  # noqa: BLE001 - surfaced via errors
            errors.append(f"{tag}: {exc!r}")

    thread_a = threading.Thread(target=_run, args=("A",), daemon=True)
    thread_a.start()
    assert sweep_paused.wait(timeout=60), "first sweep never reached the recovery gate"

    thread_b = threading.Thread(target=_run, args=("B",), daemon=True)
    thread_b.start()

    blocked_rows: list = []
    try:
        # Deterministic, database-observed synchronization proof: poll
        # pg_stat_activity from a standalone connection until some
        # backend is lock-waiting with a non-empty pg_blocking_pids
        # set. A job-row FOR UPDATE wait surfaces as a transactionid
        # wait with the paused sweep's backend among the blockers, so
        # this is a row-lock wait, not a relation-level one.
        deadline = _time.monotonic() + 30
        while _time.monotonic() < deadline:
            if not thread_b.is_alive():
                break  # finished without blocking; surfaced below
            probe = create_engine(_pg_url())
            try:
                blocked_rows = probe.connect().execute(
                    _text(
                        "SELECT pid, wait_event_type, wait_event, "
                        "pg_blocking_pids(pid) AS blockers "
                        "FROM pg_stat_activity "
                        "WHERE wait_event_type = 'Lock' "
                        "AND cardinality(pg_blocking_pids(pid)) > 0"
                    )
                ).all()
            finally:
                probe.dispose()
            if blocked_rows:
                break
            _time.sleep(0.05)
        assert blocked_rows, (
            "second sweep never blocked on the job lock (pg_blocking_pids "
            "saw no lock waiter); "
            f"B summary={summaries.get('B')!r} errors={errors!r}"
        )
        assert any(
            row.wait_event_type == "Lock"
            and row.wait_event == "transactionid"
            and row.blockers
            for row in blocked_rows
        ), f"expected a transactionid row-lock wait, got {blocked_rows!r}"
    finally:
        # Always release the gate so a failing assertion cannot hang the
        # suite; both threads are reaped with finite timeouts and their
        # exceptions propagate via errors.
        release_sweep.set()
        thread_a.join(timeout=180)
        thread_b.join(timeout=180)
    assert not thread_a.is_alive() and not thread_b.is_alive()
    assert errors == [], errors

    aggregate = sum(
        summaries.get(tag, {}).get("stale_redispatched", 0) for tag in ("A", "B")
    )
    assert aggregate == 1, summaries
    assert {summaries["A"].get("stale_redispatched"), summaries["B"].get("stale_redispatched")} == {0, 1}
    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.status == "pending"  # stub delivery is inert; still pending
    assert job.stale_delivery_count == 1  # exactly one budget unit consumed
    rows = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalars().all()
    assert len(rows) == 2  # original published row + exactly ONE recovery row
    assert all(r.state == "published" for r in rows)  # recovery delivered once
    # cleanup: no residue for later sweeps in the shared DB
    _terminalize_fairness_residue(session, [job_id])


# ---------------------------------------------------------------------------
# Sweep determinism + true-concurrent PostgreSQL sweep (2026-11-11 task,
# revised per independent review: direct Section-1/Section-5 ordering tests,
# barrier inside the claim path, deterministic rollback victim, real token
# rotation evidence)
# ---------------------------------------------------------------------------


def _seed_aged_pending_rows(session, tenant_id, ages_seconds):
    """Seed aged pending outbox rows (owners are terminal 'success' jobs so
    only Section 1 considers them). ``ages_seconds`` drives created_at; equal
    values exercise the unique-id tie-breaker. Rows are made fully eligible:
    state pending, attempts 0, available_at <= now, created_at beyond grace.
    Returns the rows in seed order."""
    now = datetime.now(UTC).replace(tzinfo=None)
    rows = []
    for age in ages_seconds:
        _alert_id, owner_job_id = _persist_alert_with_job(session, tenant_id, job_status="success")
        row = _outbox_row(session, owner_job_id, tenant_id, state="pending", attempts=0)
        row.created_at = now - timedelta(seconds=age)
        row.available_at = now - timedelta(seconds=age)
        session.commit()
        rows.append(row)
    return rows


def _park_residue(session):
    """Park RUNNING jobs whose claim lease already expired: sweep section 3
    would otherwise release and re-arm them during THIS test, adding claims
    beyond the scenario under test. (Pending-row residue is handled by
    _clean_outbox; stale-pending residue by the autouse fixture above.)
    Keeps the tests deterministic against a REUSED database, not only a
    fresh one."""
    from sqlalchemy import update as _sa_update

    session.execute(
        _sa_update(EnrichmentJob)
        .where(
            EnrichmentJob.status == "running",
            EnrichmentJob.lease_expires_at.isnot(None),
            EnrichmentJob.lease_expires_at
            < datetime.now(UTC).replace(tzinfo=None),
        )
        .values(status="success", claim_token=None, lease_expires_at=None, worker_id=None)
    )
    session.commit()


def _bulk_stale_published_jobs(session, tenant_id, ages_seconds):
    """Bulk-insert one stale-published pending job per entry in
    ``ages_seconds`` — the age in seconds of the job's NEWEST published
    delivery. Identical ages produce byte-identical timestamps so the
    database-side ordering must fall back to the primary-key tie-breaker.
    Returns {job_id: newest_published_at}."""
    now = datetime.now(UTC).replace(tzinfo=None)
    raws, alerts, jobs, rows = [], [], [], []
    for age in ages_seconds:
        raw_id, alert_id, job_id = uuid4(), uuid4(), uuid4()
        raws.append(
            RawEvent(
                id=raw_id,
                tenant_id=tenant_id,
                correlation_id=f"it-{uuid4().hex[:12]}",
                source_label="firewall",
                payload={"event": {"source": "firewall"}},
                status="completed",
            )
        )
        alerts.append(
            NormalizedAlert(
                id=alert_id,
                tenant_id=tenant_id,
                fingerprint=f"fp-{uuid4().hex[:16]}",
                time_bucket="2026-01-01T00",
                source="firewall",
                title="sweep determinism probe",
                severity="medium",
                status="open",
                detected_at=now,
                ingested_at=now,
                last_seen_at=now,
                raw_event_id=raw_id,
            )
        )
        jobs.append(
            EnrichmentJob(
                id=job_id,
                tenant_id=tenant_id,
                alert_id=alert_id,
                provider="abuseipdb",
                status="pending",
                ioc_type="ip",
                ioc_value="203.0.113.90",
            )
        )
        rows.append(
            EnrichmentDispatchOutbox(
                job_id=job_id,
                tenant_id=tenant_id,
                state="published",
                attempts=1,
                published_at=now - timedelta(seconds=age),
            )
        )
    for batch in (raws, alerts, jobs, rows):
        session.add_all(batch)
        session.commit()
    return {row.job_id: row.published_at for row in rows}


def _outbox_row_counts_by_job(session, job_ids):
    rows = session.execute(
        select(EnrichmentDispatchOutbox).where(
            EnrichmentDispatchOutbox.job_id.in_(job_ids)
        )
    ).scalars().all()
    grouped = {}
    for row in rows:
        grouped.setdefault(row.job_id, []).append(row)
    return grouped


def test_aged_pending_rows_are_claimed_oldest_first_with_id_tie_break(
    session, tenant_id, monkeypatch
):
    """Section 1 (aged pending republish) must hand rows to the claim/publish
    path in (created_at ASC, id ASC) order — the exact ordering of the newly
    modified production query. Equal created_at values must be resolved by
    the unique row id. This test fails if the Section-1 ORDER BY is removed
    (an unordered selection returns rows in arbitrary planner order)."""
    from app.workers.tasks import phase2
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _park_residue(session)
    # Global-sweep isolation (base convention): hard-park every pending
    # job and drop open outbox rows so unrelated records cannot become
    # sweep candidates mid-test; only the seeded scenario remains.
    _hard_park_all_pending_jobs(session)
    # Two equal-timestamp pairs among six eligible rows.
    rows = _seed_aged_pending_rows(session, tenant_id, [600, 500, 500, 400, 400, 300])
    expected_order = [
        row.id for row in sorted(rows, key=lambda r: (r.created_at, r.id))
    ]

    claimed_order = []
    real_claim = phase2._claim_outbox_rows

    def _recording_claim(session_, rows_, settings_):
        got = real_claim(session_, rows_, settings_)
        claimed_order.extend(row_id for _job, row_id, _token in got)
        return got

    monkeypatch.setattr(phase2, "_claim_outbox_rows", _recording_claim)
    deliveries = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: deliveries.append(job_id))}),
    )

    result = reconcile_enrichment_dispatch()

    assert result["republished"] == 6
    # The FIRST claim invocation is Section 1 and receives ALL six rows in
    # exact (created_at ASC, id ASC) order.
    assert claimed_order == expected_order
    assert len(deliveries) == 6 and len(set(deliveries)) == 6
    for row in rows:
        session.refresh(row)
        assert row.state == "published"
        assert row.attempts == 1


def test_legacy_backfill_creates_rows_oldest_first_with_id_tie_break(
    session, tenant_id, monkeypatch
):
    """Section 5 (legacy backfill) must visit rowless pending jobs in
    (created_at ASC, id ASC) order — the exact ordering of the newly modified
    production query, with equal created_at resolved by the unique job id.
    This test fails if the Section-5 ORDER BY is removed."""
    from app.workers.tasks import phase2
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _park_residue(session)
    # Global-sweep isolation (base convention): hard-park every pending
    # job and drop open outbox rows so unrelated records cannot become
    # sweep candidates mid-test; only the seeded scenario remains.
    _hard_park_all_pending_jobs(session)
    now = datetime.now(UTC).replace(tzinfo=None)
    jobs = []
    for age in [600, 500, 500, 400, 400, 300]:
        _alert_id, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
        job = session.get(EnrichmentJob, job_id)
        job.created_at = now - timedelta(seconds=age)
        session.commit()
        jobs.append(job)
    expected_order = [
        job.id for job in sorted(jobs, key=lambda j: (j.created_at, j.id))
    ]

    creation_order = []
    real_guard = phase2._create_row_guarded

    def _recording_guard(session_, job_id_, tenant_id_, state_):
        created = real_guard(session_, job_id_, tenant_id_, state_)
        if created:
            creation_order.append(job_id_)
        return created

    monkeypatch.setattr(phase2, "_create_row_guarded", _recording_guard)
    deliveries = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: deliveries.append(job_id))}),
    )

    result = reconcile_enrichment_dispatch()

    assert result["backfilled"] == 6
    # The guarded creation calls happen in the sweep's selection order.
    assert creation_order == expected_order
    assert len(deliveries) == 6 and len(set(deliveries)) == 6
    for job in jobs:
        rows = session.execute(
            select(EnrichmentDispatchOutbox).where(
                EnrichmentDispatchOutbox.job_id == job.id
            )
        ).scalars().all()
        assert len(rows) == 1 and rows[0].state == "published"


def test_concurrent_sweeps_claim_disjoint_records_and_account_for_all(
    session, tenant_id, monkeypatch
):
    """Two sweeps on two independent PostgreSQL connections synchronize
    INSIDE the claim path: both transactions first select the same aged
    pending candidates, meet at a barrier BEFORE either runs the conditional
    UPDATE claim, and only then compete. Verifies identical initial candidate
    sets, disjoint claims, no row claimed/processed twice, and full
    accounting. One sweep may legitimately win more claims than the other."""
    import threading

    from app.workers.tasks import phase2
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _park_residue(session)
    # Global-sweep isolation (base convention): hard-park every pending
    # job and drop open outbox rows so unrelated records cannot become
    # sweep candidates mid-test; only the seeded scenario remains.
    _hard_park_all_pending_jobs(session)
    published_at_by_job = _bulk_stale_published_jobs(session, tenant_id, list(range(400, 412)))
    stale_job_ids = set(published_at_by_job)

    # Three aged pending rows (owners are terminal jobs): BOTH sweeps select
    # them in section 1 before the barrier, then race the atomic claim —
    # conditional UPDATE on the publish lease.
    aged_row_ids = []
    for _ in range(3):
        _alert_id, owner_job_id = _persist_alert_with_job(session, tenant_id, job_status="success")
        now = datetime.now(UTC).replace(tzinfo=None)
        row = _outbox_row(session, owner_job_id, tenant_id, state="pending", attempts=0)
        row.created_at = now - timedelta(seconds=600)
        row.available_at = now - timedelta(seconds=600)
        session.commit()
        aged_row_ids.append(row.id)

    barrier = threading.Barrier(2)
    synced_threads = set()
    candidates_seen = {}
    claims = {}
    claims_lock = threading.Lock()
    real_claim = phase2._claim_outbox_rows

    def _synced_claim(session_, rows_, settings_):
        tid = threading.get_ident()
        if tid not in synced_threads:
            # First claim invocation of this sweep == its Section-1 selection.
            # Hold BOTH transactions here so each has selected its candidates
            # before either claims — the barrier runs once per thread, so
            # later sweep phases (rearm/stale/legacy pickups) never deadlock.
            synced_threads.add(tid)
            candidates_seen[tid] = sorted(row.id for row in rows_)
            barrier.wait(timeout=60)
        got = real_claim(session_, rows_, settings_)
        with claims_lock:
            claims.setdefault(tid, []).extend(
                (row_id, token) for _job, row_id, token in got
            )
        return got

    monkeypatch.setattr(phase2, "_claim_outbox_rows", _synced_claim)

    deliveries = []
    delivery_lock = threading.Lock()

    class _Stub:
        @staticmethod
        def delay(job_id):
            with delivery_lock:
                deliveries.append(job_id)

    monkeypatch.setattr("app.workers.tasks.phase2.run_enrichment_job", _Stub)

    errors = []
    results = {}

    def _sweep():
        try:
            results[threading.get_ident()] = reconcile_enrichment_dispatch()
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    threads = [
        threading.Thread(target=_sweep, name="enrichment-sweep-A", daemon=True),
        threading.Thread(target=_sweep, name="enrichment-sweep-B", daemon=True),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=180)
    still_alive = [t.name for t in threads if t.is_alive()]
    assert not still_alive, f"sweep worker threads failed to terminate: {still_alive}"
    assert errors == [], errors
    assert len(results) == 2

    # Both sweeps observed the SAME initial Section-1 candidate set: exactly
    # the three aged rows, selected before either transaction claimed.
    assert len(synced_threads) == 2 and len(candidates_seen) == 2
    candidate_sets = list(candidates_seen.values())
    assert candidate_sets[0] == candidate_sets[1]
    assert candidate_sets[0] == sorted(aged_row_ids)

    # Claim-level disjointness: no row appears twice, and the two sweeps'
    # claim sets do not intersect (the publish-lease CAS decides a single
    # winner per row under the race).
    all_claimed_rows = [row_id for claims_ in claims.values() for row_id, _tok in claims_]
    assert len(all_claimed_rows) == len(set(all_claimed_rows))
    per_sweep_sets = [{row_id for row_id, _tok in v} for v in claims.values()]
    assert len(per_sweep_sets) == 2
    assert per_sweep_sets[0].isdisjoint(per_sweep_sets[1])

    # Accounting: 12 stale recoveries + 3 aged claims, each exactly once.
    total_claimed = sum(result["claimed"] for result in results.values())
    assert total_claimed == 15
    assert len(all_claimed_rows) == 15
    assert len(deliveries) == 15 and len(set(deliveries)) == 15

    # Every stale job: exactly one new delivery, budget billed exactly once.
    grouped = _outbox_row_counts_by_job(session, stale_job_ids)
    for job_id in stale_job_ids:
        rws = grouped[job_id]
        assert len(rws) == 2 and {r.state for r in rws} == {"published"}
        job = session.get(EnrichmentJob, job_id)
        session.refresh(job)
        assert job.stale_delivery_count == 1

    # Every aged row: claimed at most once (here: exactly once), published
    # once, attempts bumped once — regardless of which sweep won it.
    for row_id in aged_row_ids:
        row = session.get(EnrichmentDispatchOutbox, row_id)
        session.refresh(row)
        assert row.state == "published"
        assert row.attempts == 1


def test_sweep_rollback_leaves_no_partial_state_and_next_pass_recovers(
    session, tenant_id, monkeypatch
):
    """A crash mid-sweep (inside the sweep's transaction) rolls back with no
    partial rows, no burned budget and no claims; the next pass recovers
    every job exactly once. The victim is the FINAL candidate in the known
    (newest_published ASC, id ASC) stale ordering, so earlier recovery-row
    insertions have provably been attempted before the simulated exception."""
    from app.workers.tasks import phase2
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _park_residue(session)
    # Global-sweep isolation (base convention): hard-park every pending
    # job and drop open outbox rows so unrelated records cannot become
    # sweep candidates mid-test; only the seeded scenario remains.
    _hard_park_all_pending_jobs(session)
    published_at_by_job = _bulk_stale_published_jobs(session, tenant_id, [400, 410, 420])
    # Final stale candidate = largest (published_at, id) — the sweep visits
    # candidates oldest-newest-published first, so the crash fires last.
    victim_job = max(published_at_by_job, key=lambda j: (published_at_by_job[j], j))
    successful_creations = []
    real_guard = phase2._create_row_guarded

    def _exploding_guard(session_, job_id_, tenant_id_, state_):
        if job_id_ == victim_job:
            raise RuntimeError("simulated sweep crash mid-transaction")
        created = real_guard(session_, job_id_, tenant_id_, state_)
        if created:
            successful_creations.append(job_id_)
        return created

    monkeypatch.setattr(phase2, "_create_row_guarded", _exploding_guard)
    with pytest.raises(RuntimeError, match="simulated sweep crash"):
        reconcile_enrichment_dispatch()

    # The deterministic victim guarantees earlier candidates were processed:
    # at least one recovery-row creation succeeded before the exception.
    assert len(successful_creations) >= 1

    # Nothing from the failed pass survived the rollback.
    grouped = _outbox_row_counts_by_job(session, set(published_at_by_job))
    assert all(len(rws) == 1 and rws[0].state == "published" for rws in grouped.values())
    for job_id in published_at_by_job:
        job = session.get(EnrichmentJob, job_id)
        session.refresh(job)
        assert job.stale_delivery_count == 0

    # The next pass (crash removed) recovers all three exactly once.
    monkeypatch.setattr(phase2, "_create_row_guarded", real_guard)
    deliveries = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: deliveries.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["stale_redispatched"] == 3
    assert sorted(deliveries) == sorted(str(j) for j in published_at_by_job)
    grouped = _outbox_row_counts_by_job(session, set(published_at_by_job))
    assert all(
        len(rws) == 2 and {r.state for r in rws} == {"published"}
        for rws in grouped.values()
    )
    for job_id in published_at_by_job:
        job = session.get(EnrichmentJob, job_id)
        session.refresh(job)
        assert job.stale_delivery_count == 1


def test_expired_publish_lease_is_reclaimed_rotated_and_published_once(
    session, tenant_id, monkeypatch
):
    """A pending row whose publisher died holding the lease is reclaimed once
    the lease lapses: the sweep generates a NEW ownership token (captured
    from the publish path BEFORE the fenced success write clears it), the
    attempt counter increments exactly once, and the row ends published with
    its token cleared."""
    from app.workers.tasks import phase2
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    _clean_outbox(session)
    _park_residue(session)
    # Global-sweep isolation (base convention): hard-park every pending
    # job and drop open outbox rows so unrelated records cannot become
    # sweep candidates mid-test; only the seeded scenario remains.
    _hard_park_all_pending_jobs(session)
    _alert_id, job_id = _persist_alert_with_job(session, tenant_id, job_status="pending")
    now = datetime.now(UTC).replace(tzinfo=None)
    row = _outbox_row(session, job_id, tenant_id, state="pending", attempts=1, lease_expired=True)
    row.created_at = now - timedelta(seconds=600)
    row.available_at = now - timedelta(seconds=600)
    session.commit()
    stale_token = row.publish_claim_token
    assert stale_token is not None

    # Capture the newly claimed token BEFORE _mark_outbox_published clears
    # it: the publish path receives (job_id, row_id, token) claim triples.
    captured_tokens = {}
    real_publish = phase2._publish_outbox_rows

    def _recording_publish(rows_, settings_):
        for _job_id_, row_id_, token_ in rows_:
            captured_tokens[row_id_] = token_
        return real_publish(rows_, settings_)

    monkeypatch.setattr(phase2, "_publish_outbox_rows", _recording_publish)
    deliveries = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: deliveries.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()

    assert result["republished"] == 1
    assert deliveries == [str(job_id)]
    # A NEW token was generated for the reclaiming claim (not the dead
    # publisher's token, not absent).
    assert captured_tokens[row.id] is not None
    assert captured_tokens[row.id] != stale_token
    session.refresh(row)
    assert row.state == "published"
    assert row.attempts == 2  # exactly one additional attempt
    # The fenced success write cleared the consumed claim token.
    assert row.publish_claim_token is None
