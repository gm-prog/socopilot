"""Enrichment outbox-recovery regression tests (blockers 1-4).

Covers: worker-crash re-arm (blocker 1), publisher claim-token fencing
(blocker 2), exhaustion vs active publisher leases (blocker 3), and the
auditable operator redrive (blocker 4). Legacy backfill at migration time
is covered in test_enrichment_migration.py; the sweep's legacy backfill for
never-dispatched pending jobs is covered here too.

DB-gated: requires TEST_DATABASE_URL and a runtime DATABASE_URL targeting
the same disposable PostgreSQL (the engine under test is the canonical
app.db.sync_session engine). No migrations are executed by this module;
broker publishes are stubbed at the phase2 boundary (mocked tests — real
broker/worker verification lives in test_enrichment_real_broker.py).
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
    runtime = make_url(get_settings().database_url_sync)
    test = make_url(os.environ["TEST_DATABASE_URL"])
    assert (runtime.host, runtime.port, runtime.database) == (
        test.host,
        test.port,
        test.database,
    ), "runtime sync URL does not target the test database"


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
    exact-count assertions. Park them in a terminal state first."""
    from sqlalchemy import exists as sa_exists
    from sqlalchemy import update as sa_update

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


def _clean_outbox(session):
    """The sweep is global; clear pending rows so exact-count assertions
    describe only this test's scenario."""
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
