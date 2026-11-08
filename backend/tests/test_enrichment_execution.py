"""Enrichment execution-protocol tests: duplicate delivery, concurrency,
lease reclaim, fencing, durable retries, exhaustion, missing jobs.

DB-gated: requires TEST_DATABASE_URL and a runtime DATABASE_URL targeting
the same disposable PostgreSQL (the engine under test is the canonical
app.db.sync_session engine, because begin/finalize claim jobs through it).
No migrations are executed by this module; Celery is exercised through a
fake task object (retry raises a local control-flow exception).
"""

import os
import threading
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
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
from app.db.models.enrichment import EnrichmentJob, EnrichmentResult
from app.db.models.normalized_alert import NormalizedAlert
from app.db.models.raw_event import RawEvent
from app.db.models.tenant import Tenant
from app.db.models.user import User


def _pg_url() -> str:
    """TEST_DATABASE_URL with the driver pinned to psycopg2 (a generic URL is
    kept so the alembic subprocess in test_model_migration_parity can reuse
    it; in-process engines must avoid the psycopg3 path)."""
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


class _Retry(Exception):
    """Local stand-in for celery.exceptions.Retry."""


class _FakeTask:
    def __init__(self):
        self.retries = []

    def retry(self, exc=None, countdown=None, **kwargs):
        self.retries.append({"exc": exc, "countdown": countdown})
        raise _Retry()


@pytest.fixture(scope="module")
def session():
    _require_runtime_targets_test_database()
    engine = create_engine(_pg_url())
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as s:
        yield s
    engine.dispose()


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


def _persist_alert_with_job(session, tenant_id, *, status="pending", retry_count=0):
    """A minimal alert chain plus one enrichment job for a supported IOC."""
    raw_id, alert_id = uuid4(), uuid4()
    job_id = uuid4()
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
    session.add(
        AlertIOC(tenant_id=tenant_id, alert_id=alert_id, ioc_type="ip", ioc_value="203.0.113.77")
    )
    session.add(
        EnrichmentJob(
            id=job_id,
            tenant_id=tenant_id,
            alert_id=alert_id,
            provider="abuseipdb",
            status=status,
            ioc_type="ip",
            ioc_value="203.0.113.77",
            retry_count=retry_count,
        )
    )
    session.commit()
    return alert_id, job_id


def test_duplicate_delivery_of_pending_job_runs_provider_once(session, tenant_id, monkeypatch):
    """Second delivery of a job that became terminal must NOT re-run the
    provider (terminal duplicate delivery reports the stored status)."""
    import app.workers.tasks.enrichment as em

    _, job_id = _persist_alert_with_job(session, tenant_id)
    calls = []

    def stub_provider(name):
        class _P:
            def enrich(self, ioc_type, ioc_value):
                from app.enrichment.providers.base import ProviderResult

                calls.append((ioc_type, ioc_value))
                return ProviderResult(provider=name, status="success", summary={"ok": True}, latency_ms=1)

        return _P()

    monkeypatch.setattr(em, "get_provider", stub_provider)
    fake = _FakeTask()

    first = em.run_enrichment_job_impl(fake, str(job_id))
    assert first["status"] == "success"
    second = em.run_enrichment_job_impl(fake, str(job_id))
    assert second["status"] == "success"
    assert len(calls) == 1
    assert fake.retries == []


def test_concurrent_deliveries_single_provider_call(session, tenant_id, monkeypatch):
    """Two simultaneous deliveries: the conditional claim admits exactly one
    executor; the provider runs exactly once; one result row is written."""
    import app.workers.tasks.enrichment as em

    _, job_id = _persist_alert_with_job(session, tenant_id)
    calls = []
    lock = threading.Lock()

    def stub_provider(name):
        class _P:
            def enrich(self, ioc_type, ioc_value):
                from app.enrichment.providers.base import ProviderResult

                with lock:
                    calls.append(ioc_value)
                return ProviderResult(provider=name, status="success", summary={"n": 1}, latency_ms=1)

        return _P()

    monkeypatch.setattr(em, "get_provider", stub_provider)
    barrier = threading.Barrier(2)
    outcomes = []

    def deliver():
        fake = _FakeTask()
        barrier.wait()
        outcomes.append(em.run_enrichment_job_impl(fake, str(job_id)))

    threads = [threading.Thread(target=deliver) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    statuses = sorted(o["status"] for o in outcomes)
    assert statuses.count("success") == 1
    assert statuses[0] in ("already_running", "success")
    assert len(calls) == 1

    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.status == "success"
    results = session.execute(
        select(EnrichmentResult).where(EnrichmentResult.job_id == job_id)
    ).scalars().all()
    assert len(results) == 1


def test_expired_lease_is_reclaimable(session, tenant_id, monkeypatch):
    """A claim whose lease expired is reclaimed by a new delivery, which
    then completes the job normally."""
    import app.workers.tasks.enrichment as em

    _, job_id = _persist_alert_with_job(session, tenant_id)

    def stub_provider(name):
        class _P:
            def enrich(self, ioc_type, ioc_value):
                from app.enrichment.providers.base import ProviderResult

                return ProviderResult(provider=name, status="success", summary={"late": True}, latency_ms=1)

        return _P()

    monkeypatch.setattr(em, "get_provider", stub_provider)
    fake = _FakeTask()

    # First delivery claims, then "stalls" past its lease without finishing.
    claim = em.begin_enrichment_claim(fake, str(job_id))
    assert claim.claimed
    stale = session.get(EnrichmentJob, job_id)
    stale.lease_expires_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
    session.commit()

    # Second delivery reclaims the expired lease and completes.
    outcome = em.run_enrichment_job_impl(fake, str(job_id))
    assert outcome["status"] == "success"
    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.status == "success"


def test_stale_claim_cannot_overwrite_newer_result(session, tenant_id, monkeypatch):
    """Fencing: a delivery that lost its claim must not write results."""
    import app.workers.tasks.enrichment as em

    _, job_id = _persist_alert_with_job(session, tenant_id)

    def stub_provider(name):
        class _P:
            def enrich(self, ioc_type, ioc_value):
                from app.enrichment.providers.base import ProviderResult

                # B (the rightful claimant) produces the real result; A's
                # stale finalize below tries to overwrite it with
                # summary={"stale": True} and must be refused by the fence.
                return ProviderResult(provider=name, status="success", summary={"s": 1}, latency_ms=1)

        return _P()

    monkeypatch.setattr(em, "get_provider", stub_provider)
    fake = _FakeTask()

    # Delivery A claims...
    claim_ctx = em.begin_enrichment_claim(fake, str(job_id))
    assert claim_ctx is not None and claim_ctx.claimed

    # ...lease expires and delivery B reclaims and completes.
    stale = session.get(EnrichmentJob, job_id)
    stale.lease_expires_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=5)
    session.commit()
    r_b = em.run_enrichment_job_impl(fake, str(job_id))
    assert r_b["status"] == "success"

    # Delivery A finally returns from the provider and tries to finalize with
    # its stale token: must be refused with no result row written by it.
    outcome = em.finalize_enrichment_claim(
        fake,
        str(job_id),
        claim_ctx,
        provider_status="success",
        summary={"stale": True},
        raw_response=None,
        error_message=None,
        latency_ms=1,
    )
    assert outcome["status"] == "fence_lost"

    results = session.execute(
        select(EnrichmentResult).where(EnrichmentResult.job_id == job_id)
    ).scalars().all()
    assert len(results) == 1  # only B's result
    assert results[0].summary == {"s": 1}


def test_provider_retry_semantics_preserved_and_durable(session, tenant_id, monkeypatch):
    """A provider error result with retry budget: durable retry_count + error
    result persisted, job returned to pending, Celery Retry raised (and never
    swallowed)."""
    import app.workers.tasks.enrichment as em
    from app.enrichment.providers.base import ProviderResult

    _, job_id = _persist_alert_with_job(session, tenant_id, retry_count=0)

    def stub_provider(name):
        class _P:
            def enrich(self, ioc_type, ioc_value):
                return ProviderResult(
                    provider=name, status="error", error_message="provider boom", latency_ms=2
                )

        return _P()

    monkeypatch.setattr(em, "get_provider", stub_provider)
    fake = _FakeTask()

    with pytest.raises(_Retry):
        em.run_enrichment_job_impl(fake, str(job_id))

    assert len(fake.retries) == 1
    # Bounded exponential backoff, capped at 60s: first retry of a fresh job.
    assert fake.retries[0]["countdown"] == 2

    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.status == "pending"
    assert job.retry_count == 1
    assert job.claim_token is None and job.lease_expires_at is None
    results = session.execute(
        select(EnrichmentResult).where(EnrichmentResult.job_id == job_id)
    ).scalars().all()
    assert len(results) == 1
    assert results[0].status == "error"
    assert "provider boom" in (results[0].error_message or "")


def test_exhausted_retries_end_terminal_error(session, tenant_id, monkeypatch):
    """With the retry budget exhausted, the provider error becomes a
    terminal error job (completed_at stamped, no Celery retry)."""
    import app.workers.tasks.enrichment as em
    from app.enrichment.providers.base import ProviderResult

    _, job_id = _persist_alert_with_job(
        session, tenant_id, retry_count=get_settings().enrichment_max_retries
    )

    def stub_provider(name):
        class _P:
            def enrich(self, ioc_type, ioc_value):
                return ProviderResult(
                    provider=name, status="error", error_message="still broken", latency_ms=3
                )

        return _P()

    monkeypatch.setattr(em, "get_provider", stub_provider)
    fake = _FakeTask()

    outcome = em.run_enrichment_job_impl(fake, str(job_id))
    assert outcome["status"] == "error"
    assert fake.retries == []

    job = session.get(EnrichmentJob, job_id)
    session.refresh(job)
    assert job.status == "error"
    assert job.completed_at is not None
    results = session.execute(
        select(EnrichmentResult).where(EnrichmentResult.job_id == job_id)
    ).scalars().all()
    assert len(results) == 1 and results[0].status == "error"


def test_missing_job_does_not_retry_forever(session, tenant_id, monkeypatch):
    """A delivery for a job id that does not exist reports not_found and
    never schedules a retry (permanent condition)."""
    import app.workers.tasks.enrichment as em

    fake = _FakeTask()
    outcome = em.run_enrichment_job_impl(fake, str(uuid4()))
    assert outcome["status"] == "not_found"
    assert fake.retries == []
