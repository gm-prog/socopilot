"""Enrichment job idempotency tests (dispatcher, dispatch task, outbox).

Logical identity: (tenant_id, alert_id, provider, ioc_type, ioc_value);
a no-supported-IOC job uses NULL for both IOC fields and is unique per
(tenant_id, alert_id, provider).

DB-gated: requires TEST_DATABASE_URL and a runtime DATABASE_URL targeting
the same disposable PostgreSQL (the engine under test is the canonical
app.db.sync_session engine). No migrations are executed by this module.
"""

import os
import threading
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
)
from app.db.models.normalized_alert import NormalizedAlert
from app.db.models.raw_event import RawEvent
from app.db.models.tenant import Tenant
from app.db.models.user import User


def _pg_url() -> str:
    """TEST_DATABASE_URL with the driver pinned to psycopg2.

    The URL may be generic (postgresql://) so that the alembic subprocess in
    test_model_migration_parity can use it (its async engine maps generic
    URLs to asyncpg); in-process engines must avoid the psycopg3 path.
    """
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
    """The concurrency tests here hold several canonical-engine connections
    at once. Downstream modules (e.g. test_worker_db_session_lifecycle) rely
    on single-connection pool reuse for temp-table visibility, so reset the
    canonical pool when this module finishes."""
    yield
    from app.db.sync_session import sync_engine

    sync_engine.dispose()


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


def _persist_alert(session, tenant_id, ip="203.0.113.77"):
    """A minimal raw event + normalized alert + one ip IOC, like core ingest."""
    raw_id, alert_id = uuid4(), uuid4()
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
            title="runtime-verification alert",
            severity="medium",
            status="open",
            detected_at=now,
            ingested_at=now,
            last_seen_at=now,
            raw_event_id=raw_id,
        )
    )
    session.flush()
    if ip is not None:
        session.add(
            AlertIOC(
                tenant_id=tenant_id,
                alert_id=alert_id,
                ioc_type="ip",
                ioc_value=ip,
            )
        )
    session.commit()
    return raw_id, alert_id


def _logical_identities(session, tenant_id, alert_id):
    rows = session.execute(
        select(EnrichmentJob.provider, EnrichmentJob.ioc_type, EnrichmentJob.ioc_value).where(
            EnrichmentJob.tenant_id == tenant_id,
            EnrichmentJob.alert_id == alert_id,
        )
    ).all()
    return sorted(rows)


def _header(tenant_id, alert_id) -> dict:
    return {
        "alert_id": str(alert_id),
        "tenant_id": str(tenant_id),
        "correlation_id": f"it-{uuid4().hex[:12]}",
        "raw_event_id": str(uuid4()),
    }


def test_repeated_create_jobs_is_idempotent(session, tenant_id):
    from app.enrichment.dispatcher import EnrichmentDispatcher

    _, alert_id = _persist_alert(session, tenant_id)
    d = EnrichmentDispatcher()
    first = d.create_jobs(session, tenant_id, alert_id)
    session.commit()
    ids_first = sorted(str(j.id) for j in first)
    count_first = session.execute(
        select(func.count()).select_from(EnrichmentJob).where(EnrichmentJob.tenant_id == tenant_id)
    ).scalar_one()

    for _ in range(3):
        again = d.create_jobs(session, tenant_id, alert_id)
        session.commit()
        assert sorted(str(j.id) for j in again) == ids_first

    count_again = session.execute(
        select(func.count()).select_from(EnrichmentJob).where(EnrichmentJob.tenant_id == tenant_id)
    ).scalar_one()
    assert count_again == count_first


def test_create_jobs_multiple_iocs_and_providers(session, tenant_id):
    from app.enrichment.dispatcher import EnrichmentDispatcher

    _, alert_id = _persist_alert(session, tenant_id, ip="203.0.113.10")
    session.add(
        AlertIOC(tenant_id=tenant_id, alert_id=alert_id, ioc_type="domain", ioc_value="example.test")
    )
    session.add(
        AlertIOC(
            tenant_id=tenant_id, alert_id=alert_id, ioc_type="sha256", ioc_value="a" * 64
        )
    )
    session.commit()

    jobs = EnrichmentDispatcher().create_jobs(
        session, tenant_id, alert_id, providers=("abuseipdb", "virustotal")
    )
    session.commit()
    identities = {(j.provider, j.ioc_type, j.ioc_value) for j in jobs}
    # Registry truth: abuseipdb = {ipv4, ipv6, ip}; virustotal =
    # {md5, sha1, sha256, domain, url, ipv4} — "ip" is abuseipdb-only.
    assert ("abuseipdb", "ip", "203.0.113.10") in identities
    assert ("virustotal", "domain", "example.test") in identities
    assert ("virustotal", "sha256", "a" * 64) in identities
    assert ("abuseipdb", "domain", "example.test") not in identities
    assert ("virustotal", "ip", "203.0.113.10") not in identities

    # An ipv4-typed IOC is claimed by BOTH providers.
    session.add(
        AlertIOC(tenant_id=tenant_id, alert_id=alert_id, ioc_type="ipv4", ioc_value="203.0.113.11")
    )
    session.commit()
    jobs2 = EnrichmentDispatcher().create_jobs(
        session, tenant_id, alert_id, providers=("abuseipdb", "virustotal")
    )
    session.commit()
    identities2 = {(j.provider, j.ioc_type, j.ioc_value) for j in jobs2}
    assert ("abuseipdb", "ipv4", "203.0.113.11") in identities2
    assert ("virustotal", "ipv4", "203.0.113.11") in identities2


def test_no_supported_ioc_creates_single_null_identity_job(session, tenant_id):
    from app.enrichment.dispatcher import EnrichmentDispatcher

    _, alert_id = _persist_alert(session, tenant_id, ip=None)
    # A domain IOC only: abuseipdb supports none of the alert's IOCs.
    session.add(
        AlertIOC(tenant_id=tenant_id, alert_id=alert_id, ioc_type="domain", ioc_value="example.test")
    )
    session.commit()

    d = EnrichmentDispatcher()
    first = d.create_jobs(session, tenant_id, alert_id, providers=("abuseipdb",))
    session.commit()
    assert len(first) == 1
    assert first[0].status == "skipped"
    assert first[0].ioc_type is None and first[0].ioc_value is None

    again = d.create_jobs(session, tenant_id, alert_id, providers=("abuseipdb",))
    session.commit()
    assert [str(j.id) for j in again] == [str(first[0].id)]


def test_unsupported_provider_names_are_ignored(session, tenant_id):
    from app.enrichment.dispatcher import EnrichmentDispatcher

    _, alert_id = _persist_alert(session, tenant_id)
    jobs = EnrichmentDispatcher().create_jobs(
        session, tenant_id, alert_id, providers=("not-a-provider",)
    )
    session.commit()
    assert jobs == []


def test_create_jobs_rejects_cross_tenant_alert(session, tenant_id):
    from app.enrichment.dispatcher import EnrichmentDispatcher

    _, alert_id = _persist_alert(session, tenant_id)
    other_tenant = uuid4()
    jobs = EnrichmentDispatcher().create_jobs(session, other_tenant, alert_id)
    session.commit()
    assert jobs == []


def test_unique_identity_enforced_by_database(session, tenant_id):
    """The partial unique indexes are the final arbiter: a direct duplicate
    INSERT of the same logical identity violates the database constraint."""
    from sqlalchemy.exc import IntegrityError

    _, alert_id = _persist_alert(session, tenant_id)
    job = EnrichmentJob(
        tenant_id=tenant_id,
        alert_id=alert_id,
        provider="abuseipdb",
        status="pending",
        ioc_type="ip",
        ioc_value="203.0.113.50",
    )
    session.add(job)
    session.commit()

    duplicate = EnrichmentJob(
        tenant_id=tenant_id,
        alert_id=alert_id,
        provider="abuseipdb",
        status="pending",
        ioc_type="ip",
        ioc_value="203.0.113.50",
    )
    # begin_nested FIRST (it flushes pending state on entry), then add the
    # duplicate inside the savepoint so the violation is contained.
    nested = session.begin_nested()
    session.add(duplicate)
    with pytest.raises(IntegrityError):
        session.flush()
    nested.rollback()
    session.rollback()

    rows = session.execute(
        select(func.count()).select_from(EnrichmentJob).where(
            EnrichmentJob.tenant_id == tenant_id,
            EnrichmentJob.provider == "abuseipdb",
            EnrichmentJob.ioc_value == "203.0.113.50",
        )
    ).scalar_one()
    assert rows == 1

    # The no-IOC identity is likewise unique per (tenant, alert, provider).
    skipped_a = EnrichmentJob(
        tenant_id=tenant_id, alert_id=alert_id, provider="virustotal", status="skipped"
    )
    session.add(skipped_a)
    session.commit()
    skipped_b = EnrichmentJob(
        tenant_id=tenant_id, alert_id=alert_id, provider="virustotal", status="skipped"
    )
    nested = session.begin_nested()
    session.add(skipped_b)
    with pytest.raises(IntegrityError):
        session.flush()
    nested.rollback()
    session.rollback()


def test_concurrent_create_jobs_produce_single_row(session, tenant_id):
    """Two threads racing create_jobs on separate connections produce
    exactly ONE committed row for the identity."""
    from app.enrichment.dispatcher import EnrichmentDispatcher

    _, alert_id = _persist_alert(session, tenant_id)
    barrier = threading.Barrier(2)
    results = []

    def worker():
        engine = create_engine(_pg_url())
        S = sessionmaker(bind=engine, expire_on_commit=False)
        with S() as s:
            barrier.wait()
            try:
                jobs = EnrichmentDispatcher().create_jobs(
                    s, tenant_id, alert_id, providers=("abuseipdb",)
                )
                s.commit()
                results.append([str(j.id) for j in jobs])
            except Exception:  # noqa: BLE001 - outer-commit loser is acceptable
                s.rollback()
                results.append("integrity-loser")
        engine.dispose()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    count = session.execute(
        select(func.count()).select_from(EnrichmentJob).where(
            EnrichmentJob.tenant_id == tenant_id,
            EnrichmentJob.provider == "abuseipdb",
            EnrichmentJob.ioc_value == "203.0.113.77",
        )
    ).scalar_one()
    assert count == 1
    assert len(results) == 2


def test_repeated_dispatch_task_creates_no_new_jobs_or_outbox_rows(session, tenant_id, monkeypatch):
    from app.workers.tasks.phase2 import dispatch_enrichment_jobs

    _, alert_id = _persist_alert(session, tenant_id)
    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    h1 = dispatch_enrichment_jobs(_header(tenant_id, alert_id))
    assert h1["enrichment_jobs"] == 1
    assert len(published) == 1

    job = session.execute(select(EnrichmentJob).where(EnrichmentJob.alert_id == alert_id)).scalar_one()
    rows = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job.id)
    ).scalars().all()
    assert len(rows) == 1 and rows[0].state == "published"

    published.clear()  # h1's legitimate publish is already recorded
    h2 = dispatch_enrichment_jobs(_header(tenant_id, alert_id))
    assert h2["enrichment_jobs"] == 1
    # After publish the job stays pending until a worker runs, but the
    # outbox row for it is already published, so a duplicate dispatch must
    # not re-publish or duplicate anything.
    assert published == []
    total_rows = session.execute(
        select(func.count()).select_from(EnrichmentDispatchOutbox).where(
            EnrichmentDispatchOutbox.tenant_id == tenant_id
        )
    ).scalar_one()
    assert total_rows == 1


def test_job_row_is_committed_before_worker_publish(session, tenant_id, monkeypatch):
    """The stub's separate-connection probe must already see the committed
    job row when the publish happens (commit-before-publish)."""
    from app.workers.tasks.phase2 import dispatch_enrichment_jobs

    _, alert_id = _persist_alert(session, tenant_id)
    visibility = []
    probe_engine = create_engine(_pg_url())

    def spying_delay(job_id):
        from sqlalchemy.orm import Session as _S

        with _S(bind=probe_engine) as probe:
            seen = probe.execute(
                select(func.count()).select_from(EnrichmentJob).where(EnrichmentJob.id == job_id)
            ).scalar_one()
        visibility.append(seen == 1)

    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(spying_delay)}),
    )
    dispatch_enrichment_jobs(_header(tenant_id, alert_id))
    probe_engine.dispose()
    assert visibility and all(visibility)


def test_pending_job_not_stranded_after_publish_failure(session, tenant_id, monkeypatch):
    """A broker outage at publish time must leave a durable pending outbox
    row (with the failure recorded), and the next dispatch republishes it."""
    from app.workers.tasks.phase2 import dispatch_enrichment_jobs

    _, alert_id = _persist_alert(session, tenant_id)

    def failing_delay(job_id):
        raise RuntimeError("broker unavailable (simulated)")

    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(failing_delay)}),
    )
    # The dispatch task absorbs the broker outage: the failure is reported
    # in the returned header and recorded durably on the outbox row.
    h = dispatch_enrichment_jobs(_header(tenant_id, alert_id))
    assert h["enrichment_publish_failures"] == 1

    job = session.execute(select(EnrichmentJob).where(EnrichmentJob.alert_id == alert_id)).scalar_one()
    row = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job.id)
    ).scalar_one()
    session.refresh(row)
    assert row.state == "pending"
    assert row.attempts == 1
    assert row.last_error and "broker unavailable" in row.last_error

    # Next dispatch (broker recovered) republishes the SAME row — the job
    # did not strand.
    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    h2 = dispatch_enrichment_jobs(_header(tenant_id, alert_id))
    assert h2["enrichment_dispatched"] == 1 and published == [str(job.id)]
    session.refresh(row)
    assert row.state == "published"
    # And a third dispatch does nothing further.
    published.clear()
    h3 = dispatch_enrichment_jobs(_header(tenant_id, alert_id))
    assert h3["enrichment_dispatched"] == 0 and published == []


def test_sweep_republishes_stale_pending_outbox_rows(session, tenant_id, monkeypatch):
    """Crash between commit and publish: the reconciliation sweep publishes
    the orphaned outbox row without creating duplicate jobs."""
    from app.workers.tasks.phase2 import dispatch_enrichment_jobs, reconcile_enrichment_dispatch

    # The sweep is global by design; remove pending rows left by other
    # tests/runs so the exact-count assertions below describe THIS scenario.
    session.execute(
        sa_delete(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.state == "pending")
    )
    # ...and park residue pending jobs that have no outbox row at all, so
    # the sweep's legacy backfill does not republish them mid-test.
    from sqlalchemy import exists as sa_exists
    from sqlalchemy import update as sa_update

    from app.db.models.enrichment import EnrichmentDispatchOutbox as _O

    session.execute(
        sa_update(EnrichmentJob)
        .where(
            EnrichmentJob.status == "pending",
            ~sa_exists(select(_O.id).where(_O.job_id == EnrichmentJob.id)),
        )
        .values(status="success")
    )
    session.commit()

    _, alert_id = _persist_alert(session, tenant_id)

    def crashing_delay(job_id):
        raise RuntimeError("process crashed after commit (simulated)")

    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(crashing_delay)}),
    )
    dispatch_enrichment_jobs(_header(tenant_id, alert_id))

    # Simulate the row aging past the reconcile threshold.
    row = session.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.state == "pending")
    ).scalar_one()
    stale_cutoff = datetime.now(UTC) - timedelta(
        seconds=get_settings().enrichment_reconcile_grace_seconds + 60
    )
    row.created_at = stale_cutoff
    row.attempts = 0
    row.publishing_until = None
    session.commit()

    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    result = reconcile_enrichment_dispatch()
    assert result["republished"] == 1 and published == [str(row.job_id)]
    session.refresh(row)
    assert row.state == "published"
    # No duplicate logical job was created by the recovery.
    jobs = session.execute(
        select(func.count()).select_from(EnrichmentJob).where(EnrichmentJob.alert_id == alert_id)
    ).scalar_one()
    assert jobs == 1


def test_two_concurrent_dispatches_are_safe(session, tenant_id, monkeypatch):
    """Two simultaneous dispatches of the same alert publish the pending
    job at most once and create exactly one logical job + one outbox row."""
    from app.workers.tasks.phase2 import dispatch_enrichment_jobs

    _, alert_id = _persist_alert(session, tenant_id)
    delays = []
    lock = threading.Lock()

    def synchronized_delay(job_id):
        with lock:
            delays.append(job_id)

    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(synchronized_delay)}),
    )
    barrier = threading.Barrier(2)
    totals = []

    def run_dispatch():
        barrier.wait()
        h = dispatch_enrichment_jobs(_header(tenant_id, alert_id))
        totals.append(h["enrichment_jobs"])

    threads = [threading.Thread(target=run_dispatch) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert totals and all(total == 1 for total in totals)
    job_count = session.execute(
        select(func.count()).select_from(EnrichmentJob).where(EnrichmentJob.alert_id == alert_id)
    ).scalar_one()
    assert job_count == 1
    row_count = session.execute(
        select(func.count()).select_from(EnrichmentDispatchOutbox).where(
            EnrichmentDispatchOutbox.job_id.in_(
                select(EnrichmentJob.id).where(EnrichmentJob.alert_id == alert_id)
            )
        )
    ).scalar_one()
    assert row_count == 1
    assert len(delays) <= 1


def test_replayed_event_creates_no_additional_logical_jobs(session, tenant_id, monkeypatch):
    """Full duplicate-dispatch semantics: core dispatch runs again on replay
    (recovery preserved), yet logical enrichment jobs do not multiply."""
    from app.workers.tasks.phase2 import dispatch_enrichment_jobs

    _, alert_id = _persist_alert(session, tenant_id, ip="203.0.113.200")
    published = []
    monkeypatch.setattr(
        "app.workers.tasks.phase2.run_enrichment_job",
        type("Stub", (), {"delay": staticmethod(lambda job_id: published.append(job_id))}),
    )
    dispatch_enrichment_jobs(_header(tenant_id, alert_id))
    before = _logical_identities(session, tenant_id, alert_id)
    assert before

    dispatch_enrichment_jobs(_header(tenant_id, alert_id))
    after = _logical_identities(session, tenant_id, alert_id)
    assert after == before
