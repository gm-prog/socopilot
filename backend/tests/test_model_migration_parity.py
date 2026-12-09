"""Model/migration parity tests for the drift fix (a9c3f27e51d4).

Tier 1 (no database required, runs in CI): locks the ORM metadata to the
exact index/constraint/FK names that exist in migrated PostgreSQL databases,
so metadata drift cannot silently return.

Tier 2 (opt-in, skipped unless TEST_DATABASE_URL points at a disposable
PostgreSQL with the pgvector extension available): runs the real alembic
chain and `alembic check` in a subprocess. CI does not provide a database,
so this tier is skipped there by design and is exercised manually / in
environments with a disposable database.
"""

import os
import subprocess
import sys
from pathlib import Path

# Settings requires SECRET_KEY at import time; tests never rely on a real one.
os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _metadata():
    from app.db.base import Base  # imports every model

    return Base.metadata


# --------------------------------------------------------------------------
# Tier 1: metadata manifest (no DB)
# --------------------------------------------------------------------------


def test_normalized_alerts_metadata_matches_migrated_database():
    table = _metadata().tables["normalized_alerts"]
    index_names = {idx.name for idx in table.indexes}
    assert index_names == {
        "ix_normalized_alerts_tenant_id",
        "ix_normalized_alerts_status",
        "ix_normalized_alerts_fingerprint",
        "ix_normalized_alerts_time_bucket",
        "ix_normalized_alerts_severity",
        "ix_normalized_alerts_lifecycle_state",
        "ix_normalized_alerts_raw_event_id",
        "normalized_alerts_embedding_hnsw_idx",
    }
    unique_names = {uc.name for uc in table.constraints if uc.name and "uq_" in uc.name}
    assert "uq_normalized_alerts_tenant_fingerprint_bucket" in unique_names

    hnsw = next(i for i in table.indexes if i.name == "normalized_alerts_embedding_hnsw_idx")
    assert hnsw.dialect_options["postgresql"]["using"] == "hnsw"
    assert hnsw.dialect_options["postgresql"]["ops"] == {"embedding": "vector_cosine_ops"}

    assigned_fk = next(
        fk
        for fk in table.foreign_keys
        if fk.parent.name == "assigned_to"
    )
    assert assigned_fk.name == "fk_normalized_alerts_assigned_to"
    assert assigned_fk.column.table.name == "users"
    assert assigned_fk.constraint.referred_table.name == "users"
    assert assigned_fk.ondelete == "SET NULL"


def test_alert_embeddings_single_unique_constraint_without_redundant_index():
    table = _metadata().tables["alert_embeddings"]
    # The database has exactly one uniqueness enforcement on alert_id: the
    # constraint created by migration 003. The model must not declare a
    # second (redundant) unique index on top of it.
    assert "ix_alert_embeddings_alert_id" not in {i.name for i in table.indexes}
    unique_constraints = {uc.name for uc in table.constraints if uc.name}
    assert "alert_embeddings_alert_id_key" in unique_constraints


def test_alert_embeddings_declares_the_unconstrained_typed_vector_column():
    """M4.2.2.2: the typed column is additive, nullable and unconstrained.

    Three properties are locked here, because each of them is a decision
    that a later change could silently undo:

    * the column exists and is ``nullable`` -- a row that has not been
      converted yet stays NULL and is invisible to a typed reader;
    * it is an *unconstrained* pgvector column -- the embedding dimension
      is configurable, so a fixed ``vector(768)`` would reject the vectors
      of a 384- or 1024-dimensional profile;
    * the JSONB column is untouched -- still JSONB, still NOT NULL, still
      named ``vector``.
    """
    from pgvector.sqlalchemy import Vector
    from sqlalchemy import String

    table = _metadata().tables["alert_embeddings"]
    columns = table.columns

    assert "embedding_v" in columns, columns.keys()

    typed = columns["embedding_v"]
    assert isinstance(typed.type, Vector), type(typed.type)
    # ``Vector()`` without a dimension: ``dim is None``.  A fixed
    # dimension would be ``Vector(768)`` and would reject the vectors of
    # the other supported profiles.
    assert typed.type.dim is None, typed.type.dim
    assert typed.nullable is True

    # The canonical JSONB column is unchanged.
    legacy = columns["vector"]
    assert legacy.type.__class__.__name__ == "JSONB", legacy.type
    assert legacy.nullable is False
    assert isinstance(columns["model_name"].type, String), columns["model_name"].type


def test_alert_embeddings_typed_column_carries_no_index():
    """M4.2.2.2: no index is built on the typed column.

    A composite B-tree and an ANN index are explicitly out of scope for
    this stage, and pgvector cannot build an ANN index on a column
    without a fixed dimension anyway.  The test locks the decision so
    that an index cannot appear unnoticed.
    """
    table = _metadata().tables["alert_embeddings"]

    for index in table.indexes:
        indexed = {column.name for column in index.columns}
        assert "embedding_v" not in indexed, index.name
        for column in index.columns:
            assert column.name != "embedding_v", index.name


def test_alert_embeddings_keeps_its_tenant_index():
    table = _metadata().tables["alert_embeddings"]
    assert "ix_alert_embeddings_tenant_id" in {i.name for i in table.indexes}


def test_tenant_index_names_declared_on_all_drift_affected_tables():
    metadata = _metadata()
    expected = {
        "alert_embeddings": "ix_alert_embeddings_tenant_id",
        "alert_iocs": "ix_alert_iocs_tenant_id",
        "enrichment_jobs": "ix_enrichment_jobs_tenant_id",
        "enrichment_results": "ix_enrichment_results_tenant_id",
        "ingest_dlq": "ix_ingest_dlq_tenant_id",
    }
    for table_name, index_name in expected.items():
        assert index_name in {i.name for i in metadata.tables[table_name].indexes}, table_name


def test_enrichment_and_dlq_secondary_indexes_declared():
    metadata = _metadata()
    for table_name, index_name in [
        ("enrichment_results", "ix_enrichment_results_alert_id"),
        ("enrichment_results", "ix_enrichment_results_job_id"),
        ("enrichment_results", "ix_enrichment_results_provider"),
        ("ingest_dlq", "ix_ingest_dlq_correlation_id"),
    ]:
        assert index_name in {i.name for i in metadata.tables[table_name].indexes}, table_name


def test_single_migration_head_and_forward_only_link():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert heads == ["d4e7b1a92c58"], heads
    rev = script.get_revision("d4e7b1a92c58")
    assert rev.down_revision == "e7c2a91b4d30"
    assert script.get_revision("e7c2a91b4d30").down_revision == "c3e8b7d40a71"
    assert script.get_revision("c3e8b7d40a71").down_revision == "b7e2d4a91c60"


def test_enrichment_idempotency_structures_declared():
    """Tier-1 manifest for the enrichment idempotency remediation: claim
    columns, partial unique identities, pair/status check constraints, and
    the dispatch outbox table with its open-job uniqueness."""
    metadata = _metadata()
    jobs = metadata.tables["enrichment_jobs"]
    for col in ("claim_token", "lease_expires_at", "worker_id"):
        assert col in jobs.columns, col
    index_names = {i.name for i in jobs.indexes}
    assert "uq_enrichment_jobs_ioc_identity" in index_names
    assert "uq_enrichment_jobs_no_ioc" in index_names
    ioc_identity = next(i for i in jobs.indexes if i.name == "uq_enrichment_jobs_ioc_identity")
    assert ioc_identity.unique is True
    assert ioc_identity.dialect_options["postgresql"]["where"] is not None
    check_names = {c.name for c in jobs.constraints if c.name}
    assert {
        "ck_enrichment_jobs_ioc_pair",
        "ck_enrichment_jobs_no_ioc_means_skipped",
        "ck_enrichment_jobs_status",
    } <= check_names

    assert "enrichment_dispatch_outbox" in metadata.tables
    outbox = metadata.tables["enrichment_dispatch_outbox"]
    assert "uq_enrichment_outbox_open_job" in {i.name for i in outbox.indexes}
    # Outbox-recovery revision (c3e8b7d40a71): publisher claim token +
    # redrive audit + backfill map.
    assert "publish_claim_token" in outbox.columns
    assert "enrichment_outbox_redrive_log" in metadata.tables
    assert "enrichment_outbox_backfill_map" in metadata.tables
    # Durable-retry revision (e7c2a91b4d30): persisted due time, per-job
    # redispatch budgets, and a retention-safe audit log (job/outbox
    # references are plain UUIDs without FKs so the audit survives their
    # deletion; only the tenant FK cascades).
    assert "available_at" in outbox.columns
    assert "worker_loss_count" in jobs.columns
    assert "stale_delivery_count" in jobs.columns
    redrive_log = metadata.tables["enrichment_outbox_redrive_log"]
    assert "executed_principal" in redrive_log.columns
    log_fks = {fk.column.table.name for fk in redrive_log.foreign_keys}
    assert "enrichment_jobs" not in log_fks
    assert "enrichment_dispatch_outbox" not in log_fks
    assert "tenants" in log_fks


# --------------------------------------------------------------------------
# Tier 2: live alembic parity (opt-in, disposable DB only)
# --------------------------------------------------------------------------


def _subprocess_env(database_url: str) -> dict:
    env = dict(os.environ)
    env["DATABASE_URL"] = database_url
    env["SECRET_KEY"] = "ci-test-secret-key-0123456789abcdef"
    env["APP_ENV"] = "test"
    return env


def _async_database_url(url: str) -> str:
    """The same database, addressed through an async driver.

    ``alembic/env.py`` builds an **async** engine
    (``async_engine_from_config``), so the URL it is given has to name an
    async driver.  The disposable URL of the test suite is often a
    synchronous one (the synchronous fixtures use psycopg2), and handing
    that to Alembic fails with "The asyncio extension requires an async
    driver to be used".  The conversion only touches the driver name --
    host, port, credentials and database stay exactly the same.
    """
    from sqlalchemy.engine import make_url

    parsed = make_url(url)
    if parsed.drivername in {
        "postgresql",
        "postgres",
        "postgresql+psycopg2",
        "postgres+psycopg2",
    }:
        parsed = parsed.set(drivername="postgresql+asyncpg")
    return parsed.render_as_string(hide_password=False)


def test_alembic_chain_upgrades_and_check_passes_on_disposable_database():
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        import pytest

        pytest.skip(
            "TEST_DATABASE_URL not set; live alembic parity requires a "
            "disposable PostgreSQL (with pgvector) and is not run in CI"
        )
    async_url = _async_database_url(database_url)
    for args in (["upgrade", "head"], ["check"]):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=BACKEND_DIR,
            env=_subprocess_env(async_url),
            capture_output=True,
            text=True,
            timeout=600,
        )
        assert result.returncode == 0, (args, result.stdout[-2000:], result.stderr[-2000:])
