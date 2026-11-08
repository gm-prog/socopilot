"""REAL Redis/Celery integration tests for enrichment outbox recovery.

These are NOT mocked tests: they run against a real Redis broker
(REDIS_URL via REAL_BROKER_TEST_URL), real Celery worker PROCESSES
(launched as subprocesses, solo pool), and the real disposable PostgreSQL.
The provider is the real AbuseIPDB provider code path in its
no-API-key deterministic mode (returns status="skipped" without network).

Covered scenarios (each labelled in the test docstring):
1. full dispatch chain over the real broker (dispatch -> publish -> execute);
2. crash after DB commit but before broker publication, recovered by the
   reconciliation sweep running as a real Celery task;
3. worker crash while holding a claim (expired lease + published row),
   re-armed by the sweep with a new durable delivery executed by a real
   worker;
4. duplicate broker deliveries of the same job absorbed by worker fencing
   with exactly one result row (two worker processes run concurrently);
5. durable PROVIDER RETRY over the real broker: the pending retry row (the
   exact state the retry finalize transaction commits — atomicity proven
   against real PostgreSQL in test_enrichment_recovery.py) is NOT published
   before its persisted available_at, then dispatched by the real sweep and
   executed by a real worker;
6. stale-published recovery over the real broker: a pending job whose only
   dispatch is a long-published row is re-dispatched after the grace and
   completed by a real worker (stale_delivery_count incremented);
7. sweep-vs-publisher token fencing over the real broker: a row under an
   active publisher lease is left untouched by the real sweep; once the
   lease lapses the same row is republished and executed;
8. operator redrive over the real broker: the app.ops.enrichment_redrive
   CLI (real subprocess) flips an exhausted row back to pending with a
   budget reset and audit principal, the real sweep republishes it, and a
   real worker completes the job.

Gated by: REAL_BROKER_TEST_URL (redis URL) and TEST_DATABASE_URL.
"""

import os
import signal
import subprocess
import sys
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
    # Rule: workers ALWAYS launch via the ACTIVE interpreter (sys.executable
    # -m celery), never a hard-coded virtualenv path.
    cmd = [
        sys.executable, "-m", "celery",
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
                sys.executable,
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


def _add_outbox(db, tenant_id, job_id, *, state="pending", age_seconds=0,
                due_in_seconds=None, published_seconds_ago=None, attempts=0,
                claim_active_seconds=None):
    from app.db.models.enrichment import EnrichmentDispatchOutbox

    row = EnrichmentDispatchOutbox(
        job_id=job_id, tenant_id=tenant_id, state=state, attempts=attempts
    )
    if age_seconds:
        row.created_at = datetime.now(UTC) - timedelta(seconds=age_seconds)
    if due_in_seconds is not None:
        row.available_at = datetime.now(UTC).replace(tzinfo=None) + timedelta(
            seconds=due_in_seconds
        )
    if published_seconds_ago is not None:
        row.published_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(
            seconds=published_seconds_ago
        )
    if claim_active_seconds is not None:
        row.publish_claim_token = uuid4()
        row.publishing_until = datetime.now(UTC).replace(tzinfo=None) + timedelta(
            seconds=claim_active_seconds
        )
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

    t, _alert_id, job_id = _mk_alert_and_job(db)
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


# ---------------------------------------------------------------------------
# Milestone 3 scenarios (5-8)
# ---------------------------------------------------------------------------


def test_real_durable_provider_retry_due_gating_and_execution(worker_procs, db):
    """REAL broker, scenario 5 (durable provider retry). Seeds the EXACT
    state the retry finalize transaction commits (job pending with
    retry_count=1 + a pending outbox row whose available_at is in the
    future — the row-insert atomicity is proven against real PostgreSQL in
    test_enrichment_recovery.py). Verifies over the REAL broker: the sweep
    does not publish the not-yet-due retry, and once due it dispatches it
    and a real worker completes the retried job."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    t, _alert, job_id = _mk_alert_and_job(db)
    job = db.execute(select(EnrichmentJob).where(EnrichmentJob.id == job_id)).scalar_one()
    job.retry_count = 1  # one provider attempt already durably recorded
    db.commit()
    _add_outbox(db, t, job_id, state="pending", age_seconds=180, due_in_seconds=4)

    reconcile_enrichment_dispatch.delay()
    time.sleep(6)  # beat-free window: the retry is published only once due
    row = db.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalar_one()
    db.refresh(row)
    early_attempts = row.attempts
    # Wait out the persisted backoff, then let the real sweep dispatch.
    deadline = time.time() + 6
    while time.time() < deadline:
        db.expire_all()
        if row.available_at.replace(tzinfo=UTC) <= datetime.now(UTC):
            break
        time.sleep(1)
    row.available_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
    db.commit()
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

    _poll(db, done, timeout=120, desc="due retry executed by real worker")
    job = db.execute(select(EnrichmentJob).where(EnrichmentJob.id == job_id)).scalar_one()
    db.refresh(job)
    assert job.status == "skipped"  # real provider, no API key -> deterministic skip
    db.refresh(row)
    assert row.state == "published"
    assert early_attempts == 0  # never claimed before it was due


def test_real_stale_published_recovery(worker_procs, db):
    """REAL broker, scenario 6 (stale-published recovery): a pending job
    whose only dispatch is a published row older than the grace is
    re-dispatched by the real sweep and completed by a real worker; the
    persisted stale_delivery_count budget is incremented exactly once."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    grace = int(os.environ.get("ENRICHMENT_STALE_DELIVERY_GRACE_SECONDS", "300"))
    t, _alert, job_id = _mk_alert_and_job(db)
    _add_outbox(
        db, t, job_id, state="published", age_seconds=180,
        published_seconds_ago=grace + 120,
    )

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

    _poll(db, done, timeout=120, desc="stale-published job executed by real worker")
    job = db.execute(select(EnrichmentJob).where(EnrichmentJob.id == job_id)).scalar_one()
    db.refresh(job)
    assert job.status == "skipped"
    assert job.stale_delivery_count == 1
    rows = db.execute(
        select(EnrichmentDispatchOutbox).where(EnrichmentDispatchOutbox.job_id == job_id)
    ).scalars().all()
    assert len(rows) == 2  # published history + recovery delivery
    assert all(r.state == "published" for r in rows)


def test_real_sweep_leaves_active_publisher_lease_alone(worker_procs, db):
    """REAL broker, scenario 7 (sweep-vs-publisher token fencing): a pending
    row under an ACTIVE publisher lease (fresh claim token + lease) is not
    touched by the real sweep — no republish, no exhaustion, token intact.
    After the lease lapses the sweep republishes the SAME row and a real
    worker completes the job."""
    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

    t, _alert, job_id = _mk_alert_and_job(db)
    row = _add_outbox(
        db, t, job_id, state="pending", age_seconds=180,
        attempts=1, claim_active_seconds=45,
    )
    original_token = row.publish_claim_token

    reconcile_enrichment_dispatch.delay()
    time.sleep(5)  # a real sweep pass ran while the lease is active
    db.refresh(row)
    assert row.state == "pending"
    assert row.attempts == 1
    assert row.publish_claim_token == original_token  # untouched

    # Lease lapses -> the sweep may now claim + publish it.
    row.publishing_until = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
    db.commit()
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

    _poll(db, done, timeout=120, desc="fenced row published and executed after lease lapse")
    db.refresh(row)
    assert row.state == "published"
    assert row.attempts == 2  # claim attempts are durable, never reset silently


def test_real_redrive_exhausted_row_end_to_end(worker_procs, db):
    """REAL broker, scenario 8 (operator redrive): the redrive CLI runs as a
    REAL subprocess against the disposable DB, flips the exhausted row to
    pending (attempts reset, budgets reset, audit principal recorded), then
    the real sweep republishes and a real worker completes the job."""
    from app.db.models.enrichment import EnrichmentOutboxRedriveLog

    t, _alert, job_id = _mk_alert_and_job(db)
    job = db.execute(select(EnrichmentJob).where(EnrichmentJob.id == job_id)).scalar_one()
    job.worker_loss_count = 4
    job.stale_delivery_count = 1
    db.commit()
    row = _add_outbox(db, t, job_id, state="exhausted", age_seconds=400, attempts=5)

    result = subprocess.run(
        [
            sys.executable, "-m", "app.ops.enrichment_redrive",
            "--job-id", str(job_id),
            "--requested-by", "real-broker-test@example.test / M3-scenario-8",
            "--reason", "real broker verification: exhausted row redrive end to end",
        ],
        cwd=BACKEND_DIR,
        env={**_worker_env(), "DATABASE_URL": os.environ["DATABASE_URL"]},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    db.expire_all()
    db.refresh(row)
    assert row.state == "pending" and row.attempts == 0
    db.refresh(job)
    assert job.worker_loss_count == 0 and job.stale_delivery_count == 0
    log = db.execute(
        select(EnrichmentOutboxRedriveLog).where(
            EnrichmentOutboxRedriveLog.outbox_row_id == row.id
        )
    ).scalar_one()
    assert log.executed_principal  # OS principal captured by the CLI
    assert log.requested_by == "real-broker-test@example.test / M3-scenario-8"

    from app.workers.tasks.phase2 import reconcile_enrichment_dispatch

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

    _poll(db, done, timeout=120, desc="redriven job executed by real worker")
    db.refresh(row)
    assert row.state == "published"
    job = db.execute(select(EnrichmentJob).where(EnrichmentJob.id == job_id)).scalar_one()
    db.refresh(job)
    assert job.status == "skipped"
