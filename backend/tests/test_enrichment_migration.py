"""Migration tests for the enrichment idempotency/outbox revision.

All three scenarios run the real Alembic chain in a subprocess against a
disposable, freshly created PostgreSQL database (never the verification or
any existing database). Each test gets its OWN throwaway database, created
from the server URL in ENRICHMENT_MIGRATION_TEST_SERVER_URL and dropped
afterwards:

1. fresh upgrade: head reached, unique indexes + checks + outbox table exist;
2. upgrade of a database seeded with duplicate logical enrichment jobs and
   results: duplicates preserved in the superseded archive, every result
   re-pointed to a surviving logical job, nothing deleted;
3. downgrade path: archived rows restored and re-linked, structural objects
   removed, then re-upgraded cleanly.
"""

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
# The head of the migration chain.  The typed-vector migration
# d4e7b1a92c58 was added on top of the durable-retry revision
# e7c2a91b4d30, so the head moved: the pin follows the chain, it does
# not freeze it.  The chain itself is asserted link by link below.
EXPECTED_HEAD = "d4e7b1a92c58"
#: The durable-retry revision, the direct parent of EXPECTED_HEAD and a
#: historical revision in its own right.
EXPECTED_RECOVERY_HEAD = "e7c2a91b4d30"
EXPECTED_IDEMPOTENCY_HEAD = "b7e2d4a91c60"
EXPECTED_PARENT = "a9c3f27e51d4"

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("ENRICHMENT_MIGRATION_TEST_SERVER_URL"),
        reason=(
            "requires ENRICHMENT_MIGRATION_TEST_SERVER_URL (a PostgreSQL server "
            "connection used ONLY to create/drop throwaway test databases; "
            "never an existing application database)"
        ),
    )
]


@pytest.fixture()
def fresh_db():
    """Create a brand-new empty database for one test; drop it afterwards."""
    from sqlalchemy import create_engine, text

    server_url = os.environ["ENRICHMENT_MIGRATION_TEST_SERVER_URL"]
    dbname = f"enr_mig_{uuid.uuid4().hex[:10]}"
    admin = create_engine(server_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{dbname}"'))
    finally:
        admin.dispose()
    url = server_url.rsplit("/", 1)[0] + f"/{dbname}"
    yield url
    admin = create_engine(server_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)'))
    finally:
        admin.dispose()


def _env(url: str) -> dict:
    env = dict(os.environ)
    # alembic/env.py runs migrations through the async engine (asyncpg), so
    # the subprocess receives the asyncpg form of the throwaway URL; the
    # in-process helpers keep the explicit psycopg2 form.
    env["DATABASE_URL"] = url.replace("postgresql+psycopg2://", "postgresql+asyncpg://")
    env["SECRET_KEY"] = "ci-test-secret-key-0123456789abcdef"
    env["APP_ENV"] = "test"
    return env


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=_env(url),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def _sql(url: str, statement: str, params: dict | None = None):
    from sqlalchemy import create_engine, text

    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            return conn.execute(text(statement), params or {})
    finally:
        engine.dispose()


def _fetchall(url: str, statement: str, params: dict | None = None) -> list[tuple]:
    from sqlalchemy import create_engine, text

    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return [tuple(row) for row in conn.execute(text(statement), params or {})]
    finally:
        engine.dispose()


def _seed_parent_rows(url: str) -> dict:
    """Minimal tenant/user/raw-event/alert chain at the PREVIOUS head."""
    t = uuid.uuid4()
    tenant_id = str(t)
    ids = {
        "tenant": tenant_id,
        "user": str(uuid.uuid4()),
        "raw": str(uuid.uuid4()),
        "alert": str(uuid.uuid4()),
    }
    from datetime import UTC, datetime

    ts = datetime.now(UTC).isoformat()
    _sql(
        url,
        """
        INSERT INTO tenants (id, name) VALUES (:t, :tn);
        """,
        {"t": ids["tenant"], "tn": f"mig-{t.hex[:10]}"},
    )
    _sql(
        url,
        """
        INSERT INTO users (id, tenant_id, email, hashed_password, role)
        VALUES (:u, :t, :e, 'xxxxxxxxxxxxxxxxxxxx', 'admin');
        """,
        {"u": ids["user"], "t": ids["tenant"], "e": f"mig{uuid.uuid4().hex[:8]}@example.test"},
    )
    _sql(
        url,
        """
        INSERT INTO raw_events (id, tenant_id, correlation_id, source_label,
                                payload, status, received_at)
        VALUES (:r, :t, :c, 'firewall', '{}', 'completed', :ts);
        """,
        {"r": ids["raw"], "t": ids["tenant"], "c": f"mig-{uuid.uuid4().hex[:12]}", "ts": ts},
    )
    _sql(
        url,
        """
        INSERT INTO normalized_alerts (id, tenant_id, fingerprint, time_bucket, source, title,
                                       severity, status, detected_at, ingested_at, last_seen_at,
                                       raw_event_id, normalized_payload, created_at)
        VALUES (:a, :t, :fp, '2026-01-01T00', 'firewall', 'migration probe', 'medium', 'open',
                :ts, :ts, :ts, :r, '{}', :ts);
        """,
        {
            "a": ids["alert"],
            "t": ids["tenant"],
            "fp": f"fp-{uuid.uuid4().hex[:16]}",
            "ts": ts,
            "r": ids["raw"],
        },
    )
    return ids


def _seed_duplicate_jobs(url: str, ids: dict) -> dict:
    """Two duplicate logical enrichment jobs, each with one result.

    j1 = success (becomes the survivor), j2 = pending (archived loser).
    """
    j1, j2 = str(uuid.uuid4()), str(uuid.uuid4())
    r1, r2 = str(uuid.uuid4()), str(uuid.uuid4())
    dups = {"j1": j1, "j2": j2, "r1": r1, "r2": r2}
    from datetime import UTC, datetime

    ts = datetime.now(UTC).isoformat()
    base = {
        "t": ids["tenant"],
        "a": ids["alert"],
        "p": "abuseipdb",
        "it": "ip",
        "iv": "203.0.113.77",
        "ts": ts,
    }
    _sql(
        url,
        """
        INSERT INTO enrichment_jobs (id, tenant_id, alert_id, provider, status,
                                     ioc_type, ioc_value, retry_count, created_at)
        VALUES (:j, :t, :a, :p, 'success', :it, :iv, 0, :ts);
        """,
        dict(base, j=j1),
    )
    _sql(
        url,
        """
        INSERT INTO enrichment_jobs (id, tenant_id, alert_id, provider, status,
                                     ioc_type, ioc_value, retry_count, created_at)
        VALUES (:j, :t, :a, :p, 'pending', :it, :iv, 0, :ts);
        """,
        dict(base, j=j2),
    )
    _sql(
        url,
        """
        INSERT INTO enrichment_results (id, tenant_id, alert_id, job_id, provider,
                                        status, latency_ms, created_at)
        VALUES (:r, :t, :a, :j, :p, 'success', 5, :ts);
        """,
        dict(base, r=r1, j=j1),
    )
    _sql(
        url,
        """
        INSERT INTO enrichment_results (id, tenant_id, alert_id, job_id, provider,
                                        status, latency_ms, created_at)
        VALUES (:r, :t, :a, :j, :p, 'pending', 0, :ts);
        """,
        dict(base, r=r2, j=j2),
    )
    return dups


def test_head_pin_unchanged():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    assert script.get_current_head() == EXPECTED_HEAD
    heads = script.get_revisions("heads")
    assert [r.revision for r in heads] == [EXPECTED_HEAD]
    # Chain: a9c3f27e51d4 -> b7e2d4a91c60 -> c3e8b7d40a71 -> e7c2a91b4d30
    # -> d4e7b1a92c58.  Every link is asserted, so a branch, a missing
    # migration or a re-parented revision fails here instead of silently
    # producing a second head.
    assert script.get_revision(EXPECTED_HEAD).down_revision == EXPECTED_RECOVERY_HEAD
    assert script.get_revision(EXPECTED_RECOVERY_HEAD).down_revision == "c3e8b7d40a71"
    assert script.get_revision("c3e8b7d40a71").down_revision == EXPECTED_IDEMPOTENCY_HEAD
    assert script.get_revision(EXPECTED_IDEMPOTENCY_HEAD).down_revision == EXPECTED_PARENT


def test_fresh_upgrade_reaches_head_with_structures(fresh_db):
    url = fresh_db
    result = _alembic(url, "upgrade", "head")
    assert result.returncode == 0, result.stderr[-2000:]

    current = _alembic(url, "current")
    assert EXPECTED_HEAD in current.stdout
    # ...and the database itself carries exactly that revision, so the
    # clean database really reached the head instead of merely naming it.
    stamped = _fetchall(url, "SELECT version_num FROM alembic_version")
    assert [row[0] for row in stamped] == [EXPECTED_HEAD]

    indexes = _fetchall(
        url,
        """
        SELECT indexname FROM pg_indexes
        WHERE tablename = 'enrichment_jobs'
          AND indexname IN ('uq_enrichment_jobs_ioc_identity', 'uq_enrichment_jobs_no_ioc')
        """,
    )
    assert {row[0] for row in indexes} == {
        "uq_enrichment_jobs_ioc_identity",
        "uq_enrichment_jobs_no_ioc",
    }
    checks = _fetchall(
        url,
        """
        SELECT conname FROM pg_constraint
        WHERE conrelid = 'enrichment_jobs'::regclass AND contype = 'c'
          AND conname IN (
              'ck_enrichment_jobs_ioc_pair',
              'ck_enrichment_jobs_no_ioc_means_skipped',
              'ck_enrichment_jobs_status'
          )
        """,
    )
    assert len(checks) == 3
    columns = _fetchall(
        url,
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'enrichment_jobs'
          AND column_name IN ('claim_token', 'lease_expires_at', 'worker_id')
        """,
    )
    assert {row[0] for row in columns} == {"claim_token", "lease_expires_at", "worker_id"}
    outbox = _fetchall(
        url,
        """
        SELECT indexname FROM pg_indexes
        WHERE tablename = 'enrichment_dispatch_outbox'
        """,
    )
    names = {row[0] for row in outbox}
    assert "uq_enrichment_outbox_open_job" in names
    assert "ix_enrichment_dispatch_outbox_state" in names
    assert "ix_enrichment_dispatch_outbox_tenant_id" in names

    check_res = _alembic(url, "check")
    assert check_res.returncode == 0, check_res.stdout[-2000:] + check_res.stderr[-2000:]


def test_upgrade_preserves_duplicate_history(fresh_db):
    url = fresh_db
    # Reproduce the deployed scenario: schema at the previous audited head,
    # duplicate logical jobs already present, then the new migration runs.
    assert _alembic(url, "upgrade", EXPECTED_PARENT).returncode == 0
    ids = _seed_parent_rows(url)
    dups = _seed_duplicate_jobs(url, ids)

    result = _alembic(url, "upgrade", "head")
    assert result.returncode == 0, result.stderr[-2000:]

    # Exactly one surviving logical job for the identity...
    jobs = _fetchall(
        url,
        """
        SELECT id, status FROM enrichment_jobs
        WHERE tenant_id = :t AND alert_id = :a AND provider = 'abuseipdb'
          AND ioc_type = 'ip' AND ioc_value = '203.0.113.77'
        """,
        {"t": ids["tenant"], "a": ids["alert"]},
    )
    assert len(jobs) == 1
    survivor_id, survivor_status = jobs[0]
    assert survivor_status == "success"

    # ...the loser archived in full with its superseded_by link...
    archived = _fetchall(
        url,
        """
        SELECT id, status, superseded_by FROM enrichment_jobs_superseded
        """,
    )
    assert len(archived) == 1
    assert archived[0][0] == uuid.UUID(dups["j2"])
    assert archived[0][2] == survivor_id

    # ...every result still exists, the duplicate's re-pointed to the
    # survivor...
    results = _fetchall(
        url,
        """
        SELECT id, job_id FROM enrichment_results
        """,
    )
    assert {str(row[0]) for row in results} == {dups["r1"], dups["r2"]}
    assert {row[1] for row in results} == {survivor_id}

    # ...the mapping table records exactly the results that were re-pointed:
    # the surviving job's own result stayed in place (also preserved, just
    # untouched), and every duplicate-job result moved to the survivor.
    survivor_result = dups["r1"] if survivor_id == uuid.UUID(dups["j1"]) else dups["r2"]
    duplicate_result = dups["r2"] if survivor_id == uuid.UUID(dups["j1"]) else dups["r1"]
    mapped = _fetchall(
        url,
        "SELECT result_id, from_job_id, to_job_id FROM enrichment_dup_result_map",
    )
    assert {str(row[0]) for row in mapped} == {duplicate_result}
    assert {row[1] for row in mapped} == {uuid.UUID(dups["j2"])}
    assert {row[2] for row in mapped} == {survivor_id}
    assert survivor_result  # both original results still exist (asserted above)

    # ...and nothing was deleted outright.
    total_jobs = _fetchall(url, "SELECT count(*) FROM enrichment_jobs")
    assert total_jobs[0][0] == 1
    total_archived = _fetchall(url, "SELECT count(*) FROM enrichment_jobs_superseded")
    assert total_archived[0][0] == 1

    check_res = _alembic(url, "check")
    assert check_res.returncode == 0, check_res.stdout[-2000:]


def test_downgrade_restores_archived_rows_then_reupgrades(fresh_db):
    url = fresh_db
    assert _alembic(url, "upgrade", EXPECTED_PARENT).returncode == 0
    ids = _seed_parent_rows(url)
    dups = _seed_duplicate_jobs(url, ids)
    assert _alembic(url, "upgrade", "head").returncode == 0

    result = _alembic(url, "downgrade", EXPECTED_PARENT)
    assert result.returncode == 0, result.stderr[-2000:]

    # Both original job rows are back under their original primary keys,
    # and each result is re-linked to its ORIGINAL job.
    jobs = _fetchall(
        url,
        "SELECT id, status FROM enrichment_jobs WHERE provider = 'abuseipdb'",
    )
    assert {str(row[0]) for row in jobs} == {dups["j1"], dups["j2"]}
    statuses = {str(row[0]): row[1] for row in jobs}
    assert statuses[dups["j1"]] == "success"
    assert statuses[dups["j2"]] == "pending"
    results = _fetchall(
        url,
        "SELECT id, job_id FROM enrichment_results",
    )
    assert {str(row[0]): str(row[1]) for row in results} == {
        dups["r1"]: dups["j1"],
        dups["r2"]: dups["j2"],
    }
    # The audit structures are gone again.
    assert _fetchall(
        url,
        """
        SELECT count(*) FROM information_schema.tables
        WHERE table_name IN ('enrichment_jobs_superseded', 'enrichment_dup_result_map',
                             'enrichment_dispatch_outbox')
        """,
    )[0][0] == 0

    # A subsequent re-upgrade of the restored data runs clean.
    again = _alembic(url, "upgrade", "head")
    assert again.returncode == 0, again.stderr[-2000:]


def test_backfill_creates_rows_for_preexisting_pending_jobs(fresh_db):
    """Pre-existing pending enrichment jobs with no outbox row receive one
    durable pending row during upgrade; jobs that already have rows are
    left alone; downgrade removes exactly the backfilled rows."""
    url = fresh_db
    # Upgrade to the PREVIOUS head first: the outbox table exists there and
    # we can seed a realistic mid-life database.
    assert _alembic(url, "upgrade", EXPECTED_IDEMPOTENCY_HEAD).returncode == 0
    ids = _seed_parent_rows(url)
    alert = ids["alert"]
    tenant = ids["tenant"]
    from datetime import UTC, datetime

    ts = datetime.now(UTC).isoformat()
    legacy_job = str(uuid.uuid4())  # pending, NO outbox row -> must be backfilled
    traced_job = str(uuid.uuid4())  # pending, ALREADY has a pending row -> untouched
    traced_row = str(uuid.uuid4())
    _sql(
        url,
        """
        INSERT INTO enrichment_jobs (id, tenant_id, alert_id, provider, status,
                                     ioc_type, ioc_value, retry_count, created_at)
        VALUES (:j, :t, :a, 'abuseipdb', 'pending', 'ip', '203.0.113.60', 0, :ts);
        """,
        {"j": legacy_job, "t": tenant, "a": alert, "ts": ts},
    )
    _sql(
        url,
        """
        INSERT INTO enrichment_jobs (id, tenant_id, alert_id, provider, status,
                                     ioc_type, ioc_value, retry_count, created_at)
        VALUES (:j, :t, :a, 'abuseipdb', 'pending', 'ip', '203.0.113.61', 0, :ts);
        """,
        {"j": traced_job, "t": tenant, "a": alert, "ts": ts},
    )
    _sql(
        url,
        """
        INSERT INTO enrichment_dispatch_outbox (id, tenant_id, job_id, state, attempts, created_at)
        VALUES (:o, :t, :j, 'pending', 2, :ts);
        """,
        {"o": traced_row, "t": tenant, "j": traced_job, "ts": ts},
    )

    assert _alembic(url, "upgrade", "head").returncode == 0

    rows = _fetchall(
        url,
        """
        SELECT job_id, state, attempts FROM enrichment_dispatch_outbox ORDER BY job_id
        """,
    )
    by_job = {str(row[0]): (row[1], row[2]) for row in rows}
    # legacy job backfilled exactly once, eligible for reconciliation
    assert by_job[legacy_job] == ("pending", 0)
    # traced job NOT duplicated
    assert by_job[traced_job] == ("pending", 2)
    assert len(rows) == 2

    mapped = _fetchall(url, "SELECT job_id, outbox_row_id FROM enrichment_outbox_backfill_map")
    assert len(mapped) == 1
    assert str(mapped[0][0]) == legacy_job

    # The partial unique index also guards double-backfill semantics.
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        _sql(
            url,
            """
            INSERT INTO enrichment_dispatch_outbox (id, tenant_id, job_id, state, attempts, created_at)
            VALUES (gen_random_uuid(), :t, :j, 'pending', 0, :ts);
            """,
            {"t": tenant, "j": legacy_job, "ts": ts},
        )

    # Downgrade removes exactly the backfilled row + new structures/column.
    assert _alembic(url, "downgrade", EXPECTED_IDEMPOTENCY_HEAD).returncode == 0
    rows_after = _fetchall(
        url,
        "SELECT job_id FROM enrichment_dispatch_outbox ORDER BY job_id",
    )
    assert [str(row[0]) for row in rows_after] == [traced_job]
    tables = _fetchall(
        url,
        """
        SELECT count(*) FROM information_schema.tables
        WHERE table_name IN ('enrichment_outbox_redrive_log', 'enrichment_outbox_backfill_map')
        """,
    )
    assert tables[0][0] == 0
    cols = _fetchall(
        url,
        """
        SELECT count(*) FROM information_schema.columns
        WHERE table_name = 'enrichment_dispatch_outbox' AND column_name = 'publish_claim_token'
        """,
    )
    assert cols[0][0] == 0

    # Re-upgrade clean (idempotent backfill: traced job still untouched).
    assert _alembic(url, "upgrade", "head").returncode == 0
    rows_again = _fetchall(
        url,
        "SELECT job_id, state FROM enrichment_dispatch_outbox ORDER BY job_id",
    )
    assert len(rows_again) == 2
