"""REAL Redis/Celery integration tests for enrichment outbox recovery.

These are NOT mocked tests: they run against a real Redis broker
(REDIS_URL via REAL_BROKER_TEST_URL), real Celery worker PROCESSES
(launched as subprocesses, solo pool), and the real disposable PostgreSQL.
The provider is the real AbuseIPDB provider code path in its
no-API-key deterministic mode (returns status="skipped" without network).

Covered scenarios (each labelled in the test docstring):
- full dispatch chain over the real broker (dispatch -> publish -> execute);
- crash after DB commit but before broker publication, recovered by the
  reconciliation sweep running as a real Celery task;
- worker crash while holding a claim (expired lease + published row),
  re-armed by the sweep with a new durable delivery executed by a real
  worker;
- duplicate broker deliveries of the same job absorbed by worker fencing
  with exactly one result row (two worker processes run concurrently).

Gated by: REAL_BROKER_TEST_URL (redis URL) and TEST_DATABASE_URL.
"""

import os
import signal
import subprocess
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.db.models.enrichment import EnrichmentDispatchOutbox, EnrichmentJob, EnrichmentResult

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

pytestmark = [
    pytest.mark.skipif(
        not (os.environ.get("REAL_BROKER_TEST_URL") and os.environ.get("TEST_DATABASE_URL")),
        reason=(
            "requires REAL_BROKER_TEST_URL (a REAL Redis URL) and TEST_DATABASE_URL; "
            "without a real broker these integration tests are skipped, not mocked"
        ),
    )
]


def _pg_url() -> str:
    url = make_url(os.environ["TEST_DATABASE_URL"])
    return url.set(drivername="postgresql+psycopg2").render_as_string(hide_password=False)


def _worker_env() -> dict:
    env = dict(os.environ)
    env["DATABASE_URL"] = os.environ["DATABASE_URL"]
    # Pin BOTH the broker and the result backend to the real Redis; the
    # result backend does not follow the REDIS_URL override by default.
    env["REDIS_URL"] = os.environ["REAL_BROKER_TEST_URL"]
    env["CELERY_BROKER_URL"] = os.environ["REAL_BROKER_TEST_URL"]
    env["CELERY_RESULT_BACKEND"] = os.environ["REAL_BROKER_TEST_URL"].rsplit("/", 1)[0] + "/1"
    env["SECRET_KEY"] = "ci-test-secret-key-0123456789abcdef"
    env["APP_ENV"] = "test"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


@pytest.fixture(scope="module")
def worker_procs():
    """TWO real Celery worker processes consuming processing+enrichment."""
    procs = []
    cmd = [
        "/tmp/venv-rem/bin/celery",
        "-A", "app.workers.celery_app:celery_app",
        "worker", "--loglevel=warning", "--pool=solo",
        "-Q", "processing,enrichment", "--concurrency=1",
        "--hostname", "realtest@%h",
    ]
    for _ in range(2):
        procs.append(
            subprocess.Popen(
                cmd, cwd=BACKEND_DIR, env=_worker_env(),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        )
    # Wait until at least one worker answers the ping.
    deadline = time.time() + 90
    ponged = False
    while time.time() < deadline and not ponged:
        probe = subprocess.run(
            [
                "/tmp/venv-rem/bin/python",
                "-c",
                (
                    "from app.workers.celery_app import celery_app;"
                    "import sys;"
                    "r = celery_app.control.inspect(timeout=3).ping();"
                    "sys.exit(0 if r else 1)"
                ),
            ],
            cwd=BACKEND_DIR, env=_worker_env(), capture_output=True, text=True,
            check=False,
        )
        ponged = probe.returncode == 0
        if not ponged:
            time.sleep(2)
    if not ponged:
        for p in procs:
            p.terminate()
        pytest.fail("real Celery workers did not come up within 90s")
    yield procs
    for p in procs:
        p.send_signal(signal.SIGTERM)
    deadline = time.time() + 15
    for p in procs:
        try:
            p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            p.kill()


@pytest.fixture(scope="module")
def db():
    engine = create_engine(_pg_url())
    S = sessionmaker(bind=engine, expire_on_commit=False)
    with S() as s:
        yield s
    engine.dispose()


def _poll(db, fn, timeout=90.0, interval=1.0, desc="condition"):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timeout waiting for {desc}; last={last!r}")


def _mk_alert_and_job(db, *, job_status="pending", lease_expired=False):
    from app.db.models.alert_ioc import AlertIOC
    from app.db.models.enrichment import EnrichmentJob
    from app.db.models.normalized_alert import NormalizedAlert
    from app.db.models.raw_event import RawEvent
    from app.db.models.tenant import Tenant
    from app.db.models.user import User

    t = uuid4()
    db.add(Tenant(id=t, name=f"rb-{t.hex[:10]}"))
    db.flush()
    db.add(
        User(
            id=uuid4(), tenant_id=t,
            email=f"rb{uuid4().hex[:8]}@example.test",
            hashed_password="x" * 20, role="admin",
        )
    )
    raw_id, alert_id, job_id = uuid4(), uuid4(), uuid4()
    now = datetime.now(UTC)
    db.add(
        RawEvent(
            id=raw_id, tenant_id=t, correlation_id=f"rb-{uuid4().hex[:12]}",
            source_label="firewall", payload={"event": {"source": "firewall"}},
            status="completed",
        )
    )
    db.add(
        NormalizedAlert(
            id=alert_id, tenant_id=t, fingerprint=f"fp-{uuid4().hex[:16]}",
            time_bucket="2026-01-01T00", source="firewall",
            title="real-broker probe", severity="medium", status="open",
            detected_at=now, ingested_at=now, last_seen_at=now,
            raw_event_id=raw_id,
        )
    )
    db.flush()
    db.add(AlertIOC(tenant_id=t, alert_id=alert_id, ioc_type="ip", ioc_value="203.0.113.99"))
    job = EnrichmentJob(
        id=job_id, tenant_id=t, alert_id=alert_id, provider="abuseipdb",
        status=job_status, ioc_type="ip", ioc_value="203.0.113.99",
    )
    if job_status == "running":
        job.claim_token = uuid4()
        job.worker_id = "dead-worker:1"
        job.started_at = now.replace(tzinfo=None)
        job.lease_expires_at = now.replace(tzinfo=None) - timedelta(seconds=5)
    db.add(job)
    db.commit()
    return t, alert_id, job_id


def _add_outbox(db, tenant_id, job_id, *, state="pending", age_seconds=0):
    from app.db.models.enrichment import EnrichmentDispatchOutbox

    row = EnrichmentDispatchOutbox(job_id=job_id, tenant_id=tenant_id, state=state)
    if age_seconds:
        row.created_at = datetime.now(UTC) - timedelta(seconds=age_seconds)
    db.add(row)
    db.commit()
    return row


def test_real_dispatch_chain_end_to_end(worker_procs, db):
    """REAL broker: dispatch task -> outbox commit -> publish -> worker
    executes -> terminal job + result row."""
    from app.workers.tasks.phase2 import dispatch_enrichment_jobs

    t, alert_id, _ = _mk_alert_and_job(db)
    header = {
        "alert_id": str(alert_id),
        "tenant_id": str(t),
        "correlation_id": f"rb-{uuid4().hex[:12]}",
        "raw_event_id": str(uuid4()),
    }
    async_result = dispatch_enrichment_jobs.delay(header)

    def done():
        job = db.execute(
            select(func.count())
            .select_from(EnrichmentResult)
            .where(EnrichmentResult.alert_id == alert_id)
        ).scalar_one()
        return job >= 1

    _poll(db, done, timeout=120, desc="enrichment result row from real worker")

    job_row = db.execute(
        select(EnrichmentJob).where(EnrichmentJob.alert_id == alert_id)
    ).scalar_one()
    db.refresh(job_row)
    assert job_row.status == "skipped"  # no API key -> deterministic skipped
    row = db.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_row.id)
    ).scalar_one()
    db.refresh(row)
    assert row.state == "published"
    assert async_result.get(timeout=30)["enrichment_jobs"] == 1


def test_real_crash_before_publish_recovered_by_sweep(worker_procs, db):
    """REAL broker: job+outbox committed but the broker publish never
    happened (crash after commit, before publish). The reconciliation sweep
    runs as a REAL Celery task, republishes, and a real worker completes."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    t, alert_id, job_id = _mk_alert_and_job(db)
    _add_outbox(db, t, job_id, state="pending", age_seconds=180)

    reconcile_enrichment_dispatch.delay()

    def done():
        return (
            db.execute(
                select(func.count())
                .select_from(EnrichmentResult)
                .where(EnrichmentResult.job_id == job_id)
            ).scalar_one()
            >= 1
        )

    _poll(db, done, timeout=120, desc="recovered job executed by real worker")
    job = db.execute(
        select(EnrichmentJob).where(EnrichmentJob.id == job_id)
    ).scalar_one()
    db.refresh(job)
    assert job.status == "skipped"
    row = db.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalar_one()
    db.refresh(row)
    assert row.state == "published"


def test_real_worker_crash_rearm_executes_new_delivery(worker_procs, db):
    """REAL broker: worker died holding a claim (expired lease) with its
    outbox row already 'published'. The sweep releases the lease, re-arms a
    NEW pending row, publishes it, and a real worker completes the job."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    t, _alert_id, job_id = _mk_alert_and_job(db, job_status="running", lease_expired=True)
    _add_outbox(db, t, job_id, state="published", age_seconds=180)

    reconcile_enrichment_dispatch.delay()

    def state():
        rows = db.execute(
            select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
        ).scalars().all()
        return rows

    _poll(
        db,
        lambda: (
            db.execute(
                select(func.count())
                .select_from(EnrichmentResult)
                .where(EnrichmentResult.job_id == job_id)
            ).scalar_one()
            >= 1
        ),
        timeout=120,
        desc="re-armed delivery executed by real worker",
    )
    rows = state()
    assert len(rows) >= 2  # original published row + re-armed row
    assert any(r.state == "published" for r in rows)
    job = db.execute(
        select(EnrichmentJob).where(EnrichmentJob.id == job_id)
    ).scalar_one()
    db.refresh(job)
    assert job.status == "skipped"


def test_real_duplicate_deliveries_single_result(worker_procs, db):
    """REAL broker: the same job delivered twice to TWO concurrent real
    worker processes produces exactly one provider execution (one result
    row); the duplicate is absorbed by claim/fencing."""
    from app.workers.tasks.enrichment import run_enrichment_job

    _t, _alert_id, job_id = _mk_alert_and_job(db)

    run_enrichment_job.delay(str(job_id))
    run_enrichment_job.delay(str(job_id))

    def done():
        return (
            db.execute(
                select(func.count())
                .select_from(EnrichmentResult)
                .where(EnrichmentResult.job_id == job_id)
            ).scalar_one()
            >= 1
        )

    _poll(db, done, timeout=120, desc="first delivery executed")
    # Allow the duplicate to be absorbed and settle.
    time.sleep(8)
    result_count = db.execute(
        select(func.count())
        .select_from(EnrichmentResult)
        .where(EnrichmentResult.job_id == job_id)
    ).scalar_one()
    assert result_count == 1
    job = db.execute(
        select(EnrichmentJob).where(EnrichmentJob.id == job_id)
    ).scalar_one()
    db.refresh(job)
    assert job.status == "skipped"
